"""Endpoints do PDV (ponto de venda) da API JSON."""

from decimal import Decimal

from flask import request
from sqlalchemy import func
from sqlmodel import select

from billflux.api import (
    bp,
    api_error,
    api_login_required,
    api_response,
    br_to_decimal,
)
from billflux.infra.config.database import get_session
from billflux.infra.repository.order_repository import OrderRepository
from billflux.infra.repository.payment_method_repository import (
    PaymentMethodRepository,
)
from billflux.infra.repository.product_repository import ProductRepository
from billflux.infra.repository.customer_repository import CustomerRepository
from billflux.infra.repository.product_unit_repository import ProductUnitRepository
from billflux.infra.entities.product import Product as ProductModel
from billflux.infra.entities.product_unit import ProductUnit as ProductUnitModel
from billflux.infra.entities.product_movement import (
    ProductMovement as ProductMovementModel,
)
from billflux.infra.entities.customer import Customer as CustomerModel
from billflux.infra.entities.payment_method import (
    PaymentMethod as PaymentMethodModel,
)
from billflux.infra.entities.setting import Setting as SettingModel
from billflux.services.pdv_cache import PDV_VERSION_KEY
from billflux.services.credit import (
    ensure_fiado_customer,
    register_order_credit,
)


def _pdv_stamp() -> str:
    """Huella de versión de los datos que expone ``/pdv``."""
    session = get_session()
    try:
        with session:
            version = 0
            row = session.get(SettingModel, PDV_VERSION_KEY)
            if row and row.value:
                try:
                    version = int(row.value)
                except (TypeError, ValueError):
                    version = 0

            def _max_of(model, column):
                return session.scalar(select(func.max(getattr(model, column))))

            products = session.scalar(select(func.count(ProductModel.id)))
            customers = session.scalar(select(func.count(CustomerModel.id)))
            methods = session.scalar(select(func.count(PaymentMethodModel.id)))
            return "-".join(
                [
                    f"v{version}",
                    f"p{_max_of(ProductModel, 'id') or 0}:{products}",
                    f"u{_max_of(ProductUnitModel, 'id') or 0}",
                    f"m{_max_of(ProductMovementModel, 'id') or 0}",
                    f"c{_max_of(CustomerModel, 'id') or 0}:{customers}",
                    f"pm{_max_of(PaymentMethodModel, 'id') or 0}:{methods}",
                ]
            )
    finally:
        session.close()


@bp.route("/pdv/stamp")
@api_login_required
def pdv_stamp():
    """Versión de los datos del PDV (para cache local del navegador)."""
    return api_response({"stamp": _pdv_stamp()})


def _serialize_product(product, units=None):
    data = {
        "id": product.id,
        "name": product.name,
        "price": float(product.price),
        "cost": float(product.cost),
        "stock": product.stock_quantity,
        "barcode": product.barcode or "",
    }
    if units is not None:
        data["units"] = [
            {
                "id": u.id,
                "name": u.name,
                "barcode": u.barcode or "",
                "factor": u.factor,
                "price": float(u.price),
                "is_default": u.is_default,
            }
            for u in units
        ]
    return data


def _serialize_method(method):
    return {"id": method.id, "name": method.name}


def _parse_delivery(data):
    """Extrai os dados opcionais de entrega do payload.

    Devolve ({name, phone, address, fee}, erro). Sem nenhum campo preenchido,
    devolve (None, None). A taxa é um reembolso do entregador e fica FORA da
    NFC-e; ela entra apenas no total da venda/recibo.
    """
    raw = data.get("delivery")
    if not isinstance(raw, dict):
        return None, None
    name = (raw.get("name") or "").strip() or None
    phone = (raw.get("phone") or "").strip() or None
    address = (raw.get("address") or "").strip() or None
    fee = br_to_decimal(raw.get("fee"))
    if fee is None:
        fee = Decimal("0")
    if fee < 0:
        return None, "Taxa de entrega inválida."
    if fee == 0 and not (name or phone or address):
        return None, None
    return {"name": name, "phone": phone, "address": address, "fee": fee}, None


def _parse_payments_payload(data):
    """Extrai (payments, method_id, error) do payload de fechamento.

    `payments` é lista de (method_id, Decimal) para pagamento dividido;
    `method_id` é a forma única quando não há divisão. `error` é a mensagem
    de validação quando o payload é inválido (demais campos None)."""
    method_id = None
    payments = None
    raw_payments = data.get("payments")
    method_repository = PaymentMethodRepository()
    if isinstance(raw_payments, list) and raw_payments:
        payments = []
        for entry in raw_payments:
            try:
                entry_method_id = int(entry.get("method_id"))
                amount = br_to_decimal(entry.get("amount"))
            except (TypeError, ValueError):
                return None, None, "Forma de pagamento inválida."
            if amount is None or amount <= 0:
                return None, None, "Valor de pagamento inválido."
            payment_method = method_repository.get_method(entry_method_id)
            if not payment_method or not payment_method.active:
                return None, None, "Selecione a forma de pagamento."
            payments.append((entry_method_id, amount))
    else:
        try:
            method_id = int(data.get("method_id")) if data.get("method_id") else None
        except (TypeError, ValueError):
            method_id = None
        payment_method = method_repository.get_method(method_id) if method_id else None
        if not payment_method or not payment_method.active:
            return None, None, "Selecione a forma de pagamento."
    return payments, method_id, None


def _build_receipt(order_id):
    """Monta os dados do recibo de um pedido (ou None se não existir)."""
    repository = OrderRepository()
    order = repository.get_order(order_id)
    if not order:
        return None

    method_repository = PaymentMethodRepository()
    method = method_repository.get_method(order.payment_method_id)
    items_detail = repository.get_order_items(order.id)
    products = {}
    for item in items_detail:
        product = ProductRepository().get_product(item.product_id)
        products[item.product_id] = product.name if product else "Item"

    customer_name = None
    if order.customer_id:
        from billflux.infra.repository.customer_repository import (
            CustomerRepository,
        )

        customer = CustomerRepository().get_customer(order.customer_id)
        if customer:
            customer_name = customer.name

    payments_detail = []
    received_total = Decimal("0")
    for payment_method_id, amount in repository.get_order_payments(order.id):
        received_total += amount
        payment_method = method_repository.get_method(payment_method_id)
        payments_detail.append(
            {
                "method_id": payment_method_id,
                "name": payment_method.name if payment_method else "—",
                "amount": float(amount),
            }
        )

    troco = max(Decimal("0"), received_total - order.total)

    delivery_fee = Decimal(str(getattr(order, "delivery_fee", 0) or 0))
    delivery = None
    if (
        getattr(order, "delivery_name", None)
        or getattr(order, "delivery_phone", None)
        or getattr(order, "delivery_address", None)
        or delivery_fee > 0
    ):
        delivery = {
            "name": getattr(order, "delivery_name", None),
            "phone": getattr(order, "delivery_phone", None),
            "address": getattr(order, "delivery_address", None),
            "fee": float(delivery_fee),
        }

    return {
        "order_id": order.id,
        "date": order.created_at.isoformat(),
        "total": float(order.total),
        "discount": float(order.discount or 0),
        "delivery": delivery,
        "delivery_fee": float(delivery_fee),
        "obs": order.obs,
        "payment_method": method.name if method else "—",
        "payments": payments_detail,
        "troco": float(troco),
        "customer_id": order.customer_id,
        "customer_name": customer_name,
        "items": [
            {
                "name": products[item.product_id],
                "quantity": item.quantity,
                "unit_price": float(item.unit_price),
                "subtotal": float(item.unit_price) * item.quantity,
            }
            for item in items_detail
        ],
    }


@bp.route("/pdv")
@api_login_required
def pdv():
    """Produtos ativos e formas de pagamento para o ponto de venda."""
    unit_repo = ProductUnitRepository()
    products = ProductRepository().get_active_products()
    product_ids = [p.id for p in products]
    all_units = unit_repo.get_units_for_products(product_ids)
    units_by_product = {}
    for u in all_units:
        units_by_product.setdefault(u.product_id, []).append(u)
    return api_response(
        {
            "products": [
                _serialize_product(p, units_by_product.get(p.id)) for p in products
            ],
            "methods": [
                _serialize_method(m)
                for m in PaymentMethodRepository().get_active_methods()
            ],
            "customers": [
                {"id": c.id, "name": c.name, "cpf_cnpj": c.cpf_cnpj or ""}
                for c in CustomerRepository().get_customers(active_only=True)
            ],
        }
    )


@bp.route("/pdv/complete", methods=["POST"])
@api_login_required
def complete():
    """Finaliza uma venda e devolve o recibo do pedido criado."""

    from billflux.infra.repository.cash_register_repository import (
        CashRegisterRepository,
    )

    if not CashRegisterRepository().get_open():
        return api_error(
            "Nenhum caixa aberto. Abra o caixa antes de registrar vendas.", 400
        )

    data = request.get_json(silent=True) or {}

    payments, method_id, payments_error = _parse_payments_payload(data)
    if payments_error:
        return api_error(payments_error, 400)

    items = data.get("items") or []
    if not isinstance(items, list) or not items:
        return api_error("Adicione ao menos um item ao carrinho.", 400)

    cart = []
    unit_repo = ProductUnitRepository()
    for item in items:
        try:
            product_id = int(item.get("product_id"))
            quantity = int(item.get("quantity"))
        except (TypeError, ValueError):
            continue
        if quantity <= 0:
            continue
        factor = 1
        unit_price = None
        raw_unit_id = item.get("unit_id")
        if raw_unit_id:
            try:
                unit = unit_repo.get_unit(int(raw_unit_id))
            except (TypeError, ValueError):
                unit = None
            # a apresentação precisa pertencer ao produto (preço autoritativo)
            if unit and unit.product_id == product_id:
                factor = unit.factor or 1
                unit_price = unit.price
        if unit_price is not None:
            cart.append((product_id, quantity, unit_price, factor))
        else:
            cart.append((product_id, quantity))

    if not cart:
        return api_error("Adicione ao menos um item ao carrinho.", 400)

    obs = (data.get("obs") or "").strip() or None
    customer_id = None
    raw_customer = data.get("customer_id")
    if raw_customer:
        try:
            customer_id = int(raw_customer)
        except (TypeError, ValueError):
            customer_id = None

    discount = br_to_decimal(data.get("discount"))
    if discount is None:
        discount = Decimal("0")
    if discount < 0:
        return api_error("Desconto inválido.", 400)

    delivery, delivery_error = _parse_delivery(data)
    if delivery_error:
        return api_error(delivery_error, 400)

    # Venda fiada exige cliente vinculado (gera débito no contas a receber)
    selected_method_ids = (
        [mid for mid, _ in payments] if payments is not None else [method_id]
    )
    try:
        ensure_fiado_customer(selected_method_ids, customer_id)
    except ValueError as error:
        return api_error(str(error), 400)

    repository = OrderRepository()
    try:
        order = repository.create_order(
            cart,
            method_id,
            obs=obs,
            discount=discount,
            payments=payments,
            customer_id=customer_id,
            delivery=delivery,
        )
    except ValueError as error:
        return api_error(str(error), 400)

    register_order_credit(order.id, customer_id)

    receipt = _build_receipt(order.id)
    return api_response({"order": receipt}, status=201)


@bp.route("/pdv/recibo/<int:order_id>", methods=["GET"])
@api_login_required
def receipt(order_id):
    """Dados do recibo de um pedido finalizado."""
    receipt_data = _build_receipt(order_id)
    if not receipt_data:
        return api_error("Pedido não encontrado.", 404)
    return api_response({"order": receipt_data})
