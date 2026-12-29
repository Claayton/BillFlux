"""Endpoints de vendas da API JSON (lista, lançamento avulso e exclusão)."""

import math
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from flask import request

from billflux.api import bp, api_error, api_login_required, api_response
from billflux.api.pdv import _parse_payments_payload
from billflux.infra.repository.fiscal_document_repository import (
    FiscalDocumentRepository,
)
from billflux.infra.repository.order_repository import OrderRepository
from billflux.infra.repository.payment_method_repository import (
    PaymentMethodRepository,
)
from billflux.infra.repository.product_repository import ProductRepository
from billflux.infra.repository.receivable_repository import ReceivableRepository
from billflux.infra.repository.sale_repository import SaleRepository
from billflux.infra.repository.customer_repository import CustomerRepository
from billflux.infra.repository.cash_register_repository import CashRegisterRepository
from billflux.services.audit import audit
from billflux.services.credit import fiado_amount_for_order, get_fiado_method_ids
from billflux.services.fiscal.base import ACTIVE_STATUSES
from billflux.services.text_normalize import strip_accents


def _build_range_summary(sales, orders, start, end):
    """Resumo das vendas (total, nº de vendas, dias e média) num período.

    Considera lançamentos manuais (sales) e pedidos fechados no PDV (orders),
    ignorando os cancelados."""
    total = Decimal("0")
    count = 0
    days = set()

    for sale in sales:
        if sale.cancelled:
            continue
        if start <= sale.date <= end:
            total += sale.total
            count += 1
            days.add(sale.date)

    for order in orders:
        if order.cancelled:
            continue
        order_date = order.created_at.date()
        if start <= order_date <= end:
            total += order.total
            count += 1
            days.add(order_date)

    avg = total / len(days) if days else Decimal("0")

    return {"total": total, "count": count, "days": len(days), "avg": avg}


def _build_periods(sales, orders, today):
    """Resumos por período."""
    month_start = today.replace(day=1)
    prev_month_end = month_start - timedelta(days=1)
    prev_month_start = prev_month_end.replace(day=1)

    raw = {
        "hoje": _build_range_summary(sales, orders, today, today),
        "7d": _build_range_summary(sales, orders, today - timedelta(days=6), today),
        "mes": _build_range_summary(sales, orders, month_start, today),
        "mes_anterior": _build_range_summary(
            sales, orders, prev_month_start, prev_month_end
        ),
    }

    return {
        key: {
            "total": str(value["total"]),
            "count": value["count"],
            "days": value["days"],
            "avg": str(value["avg"]),
        }
        for key, value in raw.items()
    }


def _order_detail(order):
    """Dados extras de um pedido PDV: hora e itens (nome + quantidade)."""
    repository = OrderRepository()
    items_detail = repository.get_order_items(order.id)
    products = {}
    for item in items_detail:
        product = ProductRepository().get_product(item.product_id)
        products[item.product_id] = product.name if product else "Item"
    return {
        "time": order.created_at.strftime("%H:%M") if order.created_at else None,
        "items": [
            {"name": products[item.product_id], "quantity": item.quantity}
            for item in items_detail
        ],
    }


def _sale_fiscal(document):
    """Situação fiscal resumida da venda (None quando ainda não há nota)."""
    if document is None:
        return None
    return {
        "id": document.id,
        "status": document.status,
        "has_xml": bool(document.xml),
        "has_danfe": bool(document.danfe),
        "error_message": document.error_message or "",
    }


def _parse_register_dt(value):
    """Converte 'YYYY-MM-DD HH:MM:SS' (ou datetime) em datetime."""
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None


def _caixa_sessions():
    """Sessões de caixa mais recentes (inclusive a aberta), ordenadas."""
    registers = CashRegisterRepository().get_history(limit=60)
    sessions = [
        {
            "id": cr.id,
            "opened_at": cr.opened_at,
            "closed_at": cr.closed_at,
            "status": cr.status,
        }
        for cr in registers
    ]
    sessions.sort(key=lambda s: s["opened_at"] or "")
    return sessions


def _caixa_id_for_datetime(when, sessions):
    """Sessão de caixa que contém o instante informado (ou None)."""
    for session in sessions:
        opened = _parse_register_dt(session["opened_at"])
        closed = _parse_register_dt(session["closed_at"])
        if opened and opened <= when and (closed is None or when <= closed):
            return session["id"]
    return None


def _caixa_id_for_day(day, sessions):
    """Sessão de caixa que cobre o dia (vendas avulsas não têm hora)."""
    found = None
    for session in sessions:
        opened = _parse_register_dt(session["opened_at"])
        closed = _parse_register_dt(session["closed_at"])
        if not opened:
            continue
        if opened.date() <= day and (closed is None or closed.date() >= day):
            if found is None or opened > _parse_register_dt(found["opened_at"]):
                found = session
    return found["id"] if found else None


def _combine_sales(
    sales,
    orders,
    payment_names,
    caixa_opened_at=None,
    sessions=None,
    with_details=True,
):
    """Junta vendas avulsas (manuais) e pedidos do PDV numa única lista.

    `caixa_opened_at` (datetime ou None) marca o início do caixa aberto e
    permite sinalizar quais vendas pertencem ao caixa atual (`in_caixa`).
    `sessions` associa cada venda à sessão de caixa (`caixa_id`), pra separar
    onde um caixa foi fechado e outro aberto.
    Com ``with_details=False`` não busca itens (evita N+1); a página atual
    preenche os itens depois, só para as linhas exibidas."""

    sessions = sessions or []
    combined = []
    for sale in sales:
        combined.append(
            {
                "kind": "manual",
                "id": sale.id,
                "date": sale.date,
                "total": sale.total,
                "obs": sale.obs,
                "time": None,
                "items": [],
                "payment": None,
                "cancelled": sale.cancelled,
                "caixa_id": _caixa_id_for_day(sale.date, sessions),
                "in_caixa": (
                    caixa_opened_at is not None and sale.date >= caixa_opened_at.date()
                ),
            }
        )
    for order in orders:
        detail = _order_detail(order) if with_details else None
        combined.append(
            {
                "kind": "pdv",
                "id": order.id,
                "date": order.created_at.date(),
                "total": order.total,
                "delivery_fee": float(order.delivery_fee or 0),
                "obs": order.obs,
                "time": (
                    detail["time"]
                    if detail
                    else (
                        order.created_at.strftime("%H:%M") if order.created_at else None
                    )
                ),
                "items": detail["items"] if detail else None,
                "payment": payment_names.get(order.payment_method_id, "—"),
                "cancelled": order.cancelled,
                "caixa_id": _caixa_id_for_datetime(order.created_at, sessions),
                "in_caixa": (
                    caixa_opened_at is not None and order.created_at >= caixa_opened_at
                ),
            }
        )
    return sorted(combined, key=lambda item: item["date"], reverse=True)


def _parse_iso_date(raw):
    """Converte 'YYYY-MM-DD' em date; inválido/ausente vira None."""
    text = (raw or "").strip()
    if not text:
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None


def _sales_payload(
    page=1,
    per_page=20,
    status=None,
    q=None,
    start=None,
    end=None,
    only_caixa=False,
):
    """Dados da página de vendas com paginação server-side do histórico."""
    list_sales = SaleRepository().get_sales()
    orders = OrderRepository().get_orders()
    open_register = CashRegisterRepository().get_open()
    caixa_opened_at = None
    if open_register:
        try:
            caixa_opened_at = datetime.strptime(
                open_register.opened_at, "%Y-%m-%d %H:%M:%S"
            )
        except (TypeError, ValueError):
            caixa_opened_at = None

    today = date.today()
    periods = {
        key: {**p, "total": float(p["total"]), "avg": float(p["avg"])}
        for key, p in _build_periods(list_sales, orders, today).items()
    }
    if start and end:
        if start > end:
            start, end = end, start
        custom = _build_range_summary(list_sales, orders, start, end)
        periods["custom"] = {
            "total": float(custom["total"]),
            "count": custom["count"],
            "days": custom["days"],
            "avg": float(custom["avg"]),
        }
    elif start or end:
        start = end = None

    payment_names = {
        method.id: method.name for method in PaymentMethodRepository().get_methods()
    }
    sessions = _caixa_sessions()
    # Lista leve (sem itens) → evita N+1; os itens são buscados só na página.
    all_sales = _combine_sales(
        list_sales,
        orders,
        payment_names,
        caixa_opened_at,
        sessions,
        with_details=False,
    )

    # Base da tela: período escolhido (ou caixa atual). Os presets do topo
    # mandam 'start'/'end'; o resumo de cada preset continua vindo de periods.
    base = all_sales
    if only_caixa:
        base = [s for s in base if s["in_caixa"]]
    if start and end:
        base = [s for s in base if start <= s["date"] <= end]

    status_counts = {
        "todas": len(base),
        "ativas": sum(1 for s in base if not s["cancelled"]),
        "canceladas": sum(1 for s in base if s["cancelled"]),
    }
    in_caixa = [s for s in all_sales if s["in_caixa"] and not s["cancelled"]]
    cx_total = sum(float(s["total"]) for s in in_caixa)
    cx_days = len({s["date"].isoformat() for s in in_caixa})
    caixa_summary = {
        "total": cx_total,
        "count": len(in_caixa),
        "days": cx_days,
        "avg": (cx_total / cx_days) if cx_days else 0,
    }

    # Filtros (status + busca por id/observação/forma de pagamento).
    filtered = base
    if status in ("ativas", "canceladas"):
        want_cancelled = status == "canceladas"
        filtered = [s for s in filtered if bool(s["cancelled"]) == want_cancelled]
    term = strip_accents((q or "").strip()).lower()
    if term:
        filtered = [
            s
            for s in filtered
            if term
            in " ".join(
                [
                    str(s["id"]),
                    strip_accents(s.get("obs") or "").lower(),
                    strip_accents(s.get("payment") or "").lower(),
                ]
            )
        ]

    try:
        per_page = int(per_page)
    except (TypeError, ValueError):
        per_page = 20
    per_page = min(max(per_page, 1), 100)
    total = len(filtered)
    pages = max(1, math.ceil(total / per_page))
    try:
        page = int(page)
    except (TypeError, ValueError):
        page = 1
    page = min(max(page, 1), pages)
    offset = (page - 1) * per_page
    page_sales = filtered[offset : offset + per_page]

    # Itens só das linhas da página atual.
    orders_by_id = {o.id: o for o in orders}
    for item in page_sales:
        if item["kind"] == "pdv" and item["items"] is None:
            order = orders_by_id.get(item["id"])
            if order is not None:
                detail = _order_detail(order)
                item["time"] = detail["time"]
                item["items"] = detail["items"]

    fiscal_by_order = FiscalDocumentRepository().get_by_orders(
        item["id"] for item in page_sales if item["kind"] == "pdv"
    )

    return {
        "today": today.isoformat(),
        "caixa": {
            "open": open_register is not None,
            "opened_at": open_register.opened_at if open_register else None,
        },
        "caixa_sessions": sessions,
        "periods": periods,
        "range": {
            "start": start.isoformat() if start else None,
            "end": end.isoformat() if end else None,
        },
        "caixa_summary": caixa_summary,
        "status_counts": status_counts,
        "pagination": {
            "page": page,
            "per_page": per_page,
            "total": total,
            "pages": pages,
        },
        "sales": [
            {
                "kind": item["kind"],
                "id": item["id"],
                "date": item["date"].isoformat(),
                "total": float(item["total"]),
                "obs": item["obs"],
                "time": item["time"],
                "items": item["items"],
                "payment": item["payment"],
                "cancelled": item["cancelled"],
                "caixa_id": item["caixa_id"],
                "in_caixa": item["in_caixa"],
                "fiscal": (
                    _sale_fiscal(fiscal_by_order.get(item["id"]))
                    if item["kind"] == "pdv"
                    else None
                ),
            }
            for item in page_sales
        ],
    }


def _normalize_total(raw):
    """Aceita '150,50', '150.50' ou '150' e devolve Decimal."""
    text = raw.strip()
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    return Decimal(text)


@bp.route("/sales")
@api_login_required
def sales_list():
    """Histórico de vendas paginado + resumos por período."""
    return api_response(
        _sales_payload(
            page=request.args.get("page", default=1, type=int) or 1,
            per_page=request.args.get("per_page", default=20, type=int) or 20,
            status=(request.args.get("status") or "").strip() or None,
            q=(request.args.get("q") or "").strip() or None,
            start=_parse_iso_date(request.args.get("start")),
            end=_parse_iso_date(request.args.get("end")),
            only_caixa=(request.args.get("caixa") or "") in ("1", "true"),
        )
    )


@bp.route("/sales", methods=["POST"])
@api_login_required
def sales_create():
    """Cria ou atualiza (upsert pela data) o lançamento avulso do dia."""
    formated_date, formated_total, obs, error = _parse_sale_data(
        request.get_json(silent=True) or {}
    )
    if error:
        return api_error(error, 400)

    SaleRepository().insert_sale(formated_date, formated_total, obs)
    return api_response(_sales_payload(), status=201)


@bp.route("/sales/<int:sale_id>", methods=["DELETE"])
@api_login_required
def sales_delete(sale_id):
    """Exclui definitivamente um lançamento avulso de venda."""
    if SaleRepository().delete_sale(sale_id):
        return api_response(_sales_payload())
    return api_error("Venda não encontrada.", 404)


@bp.route("/sales/<int:sale_id>/cancel", methods=["POST"])
@api_login_required
def sales_cancel(sale_id):
    """Cancela uma venda avulsa mantendo-a na lista (marca como cancelada)."""
    repository = SaleRepository()
    sale = repository.get_sale(sale_id)
    if not sale:
        return api_error("Venda não encontrada.", 404)
    if not repository.cancel_sale(sale_id):
        return api_error("Venda já cancelada.", 400)
    data = request.get_json(silent=True) or {}
    audit(
        "sale.cancel",
        entity="sale",
        entity_id=sale_id,
        details={
            "total": str(sale.total),
            "reason": (data.get("reason") or "").strip() or None,
        },
    )
    return api_response(_sales_payload())


def _parse_sale_data(data):
    """Valida data/total de uma venda avulsa e devolve (date, Decimal, obs)."""
    sale_date = data.get("date")
    total = data.get("total")
    obs = (data.get("obs") or "").strip() or None

    if not sale_date or not total:
        return None, None, None, "Data e total são obrigatórios."

    try:
        formated_date = datetime.strptime(sale_date, "%Y-%m-%d").date()
        formated_total = _normalize_total(total)
    except (InvalidOperation, ValueError):
        return None, None, None, "Data ou valor inválidos."

    if formated_total <= 0:
        return None, None, None, "O total deve ser maior que zero."

    return formated_date, formated_total, obs, None


@bp.route("/sales/<int:sale_id>", methods=["PUT"])
@api_login_required
def sales_edit(sale_id):
    """Edita uma venda avulsa (valor, data e observações)."""
    repository = SaleRepository()
    sale = repository.get_sale(sale_id)
    if not sale:
        return api_error("Venda não encontrada.", 404)
    if sale.cancelled:
        return api_error("Venda cancelada não pode ser editada.", 400)

    formated_date, formated_total, obs, error = _parse_sale_data(
        request.get_json(silent=True) or {}
    )
    if error:
        return api_error(error, 400)

    repository.delete_sale(sale_id)
    repository.insert_sale(formated_date, formated_total, obs)
    return api_response(_sales_payload())


def _parse_order_items(data):
    """Extrai e valida os itens de um pedido PDV."""
    items = data.get("items") or []
    if not isinstance(items, list) or not items:
        return None, "Adicione ao menos um item ao pedido."

    cart = []
    for item in items:
        try:
            product_id = int(item.get("product_id"))
            quantity = int(item.get("quantity"))
        except (TypeError, ValueError):
            continue
        if quantity <= 0:
            continue
        if "id" in item:
            # id da linha do pedido; null = produto adicionado agora
            try:
                item_id = int(item["id"]) if item["id"] is not None else None
            except (TypeError, ValueError):
                return None, "Item do pedido inválido."
            cart.append((product_id, quantity, item_id))
        else:
            cart.append((product_id, quantity))

    if not cart:
        return None, "Adicione ao menos um item ao pedido."
    return cart, None


@bp.route("/sales/orders/<int:order_id>", methods=["GET"])
@api_login_required
def order_detail(order_id):
    """Dados de edição de um pedido PDV (itens com ids e forma de pagamento)."""
    repository = OrderRepository()
    order = repository.get_order(order_id)
    if not order:
        return api_error("Pedido não encontrado.", 404)

    items = repository.get_order_items(order_id)
    products = {}
    for item in items:
        product = ProductRepository().get_product(item.product_id)
        products[item.product_id] = product

    return api_response(
        {
            "order": {
                "id": order.id,
                "obs": order.obs,
                "method_id": order.payment_method_id,
                "discount": float(order.discount or 0),
                "delivery_fee": float(order.delivery_fee or 0),
                "payments": [
                    {"method_id": method_id, "amount": float(amount)}
                    for method_id, amount in repository.get_order_payments(order_id)
                ],
                "items": [
                    {
                        "id": item.id,
                        "product_id": item.product_id,
                        "name": (
                            products[item.product_id].name
                            if products.get(item.product_id)
                            else "Item"
                        ),
                        "quantity": item.quantity,
                        "unit_price": float(item.unit_price),
                        "factor": item.factor or 1,
                    }
                    for item in items
                ],
            }
        }
    )


@bp.route("/sales/orders/<int:order_id>/cancel", methods=["POST"])
@api_login_required
def order_cancel(order_id):
    """Cancela uma venda do PDV mantendo-a na lista: marca como cancelada,
    restaura o estoque dos itens, cancela a NFC-e (quando houver) e o débito
    fiado. Se a SEFAZ recusar o cancelamento da nota (ex.: fora do prazo), a
    venda NÃO é cancelada."""
    data = request.get_json(silent=True) or {}
    reason = (data.get("reason") or "").strip() or None
    details = {"reason": reason}

    from billflux.services.fiscal import FiscalError, FiscalService

    order = OrderRepository().get_order(order_id)
    if not order or order.cancelled:
        return api_error("Pedido não encontrado ou já cancelado.", 400)

    try:
        fiscal_document = FiscalService().cancelar_por_venda(order_id, reason or "")
    except FiscalError as error:
        return api_error(str(error), 400)

    if not OrderRepository().cancel_order(order_id):
        return api_error("Pedido não encontrado ou já cancelado.", 400)

    if fiscal_document:
        details["fiscal_document_id"] = fiscal_document.id
        details["fiscal_status"] = fiscal_document.status
        audit(
            "fiscal.cancel",
            entity="fiscal_document",
            entity_id=fiscal_document.id,
            details={"order_id": order_id, "reason": reason},
        )

    receivable = ReceivableRepository().cancel_by_order(order_id)
    if receivable:
        details["credit_cancelled"] = round(float(receivable.amount or 0), 2)
        audit(
            "credit.cancel",
            entity="receivable",
            entity_id=receivable.id,
            details={
                "order_id": order_id,
                "reason": "venda cancelada",
                "paid": round(float(receivable.paid_amount or 0), 2),
            },
        )
    audit("order.cancel", entity="order", entity_id=order_id, details=details)
    return api_response(_sales_payload())


@bp.route("/sales/orders/<int:order_id>", methods=["PUT"])
@api_login_required
def order_edit(order_id):
    """Edita uma venda do PDV (itens, forma de pagamento e observações)."""
    data = request.get_json(silent=True) or {}

    payments, method_id, payments_error = _parse_payments_payload(data)
    if payments_error:
        return api_error(payments_error, 400)
    selected_ids = [mid for mid, _ in payments] if payments else [method_id]

    order_repo = OrderRepository()
    order = order_repo.get_order(order_id)
    if not order:
        return api_error("Pedido não encontrado.", 404)
    # A nota já vale (ou está sendo autorizada) na SEFAZ com estes itens e
    # valores: editar a venda a deixaria diferente do documento fiscal.
    document = FiscalDocumentRepository().get_by_order(order_id)
    if document and document.status not in ACTIVE_STATUSES:
        # "Pendente" após falha de rede pode já estar autorizada na SEFAZ.
        from billflux.services.fiscal import FiscalError, FiscalService

        try:
            document = FiscalService().confirmar_situacao(document)
        except FiscalError as error:
            return api_error(str(error), 409)
        # A consulta sai da fila de gravações: a venda pode ter mudado.
        order = order_repo.get_order(order_id)
    if document and document.status in ACTIVE_STATUSES:
        return api_error(
            "Esta venda tem NFC-e autorizada ou em autorização e não pode ser "
            "editada. Para corrigir, cancele a venda e refaça.",
            409,
        )
    if get_fiado_method_ids().intersection(selected_ids):
        if not order.customer_id:
            return api_error(
                "Venda fiada: vincule um cliente à venda antes de usar 'Fiado'.",
                400,
            )
        customer = CustomerRepository().get_customer(order.customer_id)
        if not customer or not customer.active:
            return api_error("Cliente da venda inválido para fiado.", 400)

    cart, error = _parse_order_items(data)
    if error:
        return api_error(error, 400)

    obs = (data.get("obs") or "").strip() or None

    try:
        order_repo.update_order(order_id, cart, method_id, obs=obs, payments=payments)
    except ValueError as error_message:
        return api_error(str(error_message), 400)

    # Reconcilia o débito fiado após a edição (forma ou valor podem ter
    # mudado). Se o valor fiado é o mesmo, o débito fica como está: recriá-lo
    # apagaria o que o cliente já pagou.
    receivable_repo = ReceivableRepository()
    fiado_total = fiado_amount_for_order(order_id)
    current = receivable_repo.get_by_order(order_id)
    if current and not current.cancelled and current.amount == fiado_total:
        return api_response(_sales_payload())

    cancelled_receivable = receivable_repo.cancel_by_order(
        order_id, reason="venda editada"
    )
    if cancelled_receivable:
        audit(
            "credit.cancel",
            entity="receivable",
            entity_id=cancelled_receivable.id,
            details={
                "order_id": order_id,
                "reason": "venda editada",
                "paid": round(float(cancelled_receivable.paid_amount or 0), 2),
            },
        )
    if fiado_total > 0:
        receivable_repo.create(
            order_id=order_id,
            customer_id=order.customer_id,
            amount=float(fiado_total),
            obs=f"Venda #{order_id} (editada)",
        )
        audit(
            "credit.sale",
            entity="order",
            entity_id=order_id,
            details={
                "customer_id": order.customer_id,
                "amount": round(float(fiado_total), 2),
                "source": "edit",
            },
        )
    return api_response(_sales_payload())


@bp.route("/sales/recibo/<int:sale_id>", methods=["GET"])
@api_login_required
def manual_receipt(sale_id):
    """Recibo de uma venda avulsa, no mesmo formato do recibo do PDV."""
    sale = SaleRepository().get_sale(sale_id)
    if not sale:
        return api_error("Venda não encontrada.", 404)

    receipt = {
        "order_id": sale.id,
        "date": datetime.combine(sale.date, datetime.min.time()).isoformat(),
        "total": float(sale.total),
        "discount": 0.0,
        "obs": sale.obs,
        "payment_method": None,
        "items": [
            {
                "name": "Venda avulsa",
                "quantity": 1,
                "unit_price": float(sale.total),
                "subtotal": float(sale.total),
            }
        ],
    }
    return api_response({"order": receipt})
