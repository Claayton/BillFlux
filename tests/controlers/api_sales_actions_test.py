"""Tests for sales actions: edit manual, cancel/edit PDV and manual receipt."""

from datetime import date
from decimal import Decimal

from billflux.infra.repository.payment_method_repository import (
    PaymentMethodRepository,
)
from billflux.infra.repository.product_repository import ProductRepository
from billflux.infra.repository.order_repository import OrderRepository
from billflux.infra.repository.sale_repository import SaleRepository
from billflux.infra.repository.cash_register_repository import CashRegisterRepository


def _csrf(client):
    response = client.get("/api/auth/csrf")
    assert response.status_code == 200
    return response.get_json()["csrf_token"]


def _make_order(name="Item PDV", price="10.00", qty=3, stock=10):
    product = ProductRepository().insert_product(
        name=name, price=Decimal(price), stock_quantity=stock
    )
    method = PaymentMethodRepository().get_active_methods()[0]
    order = OrderRepository().create_order([(product.id, qty)], method.id)
    return product, method, order


def test_sales_payload_marks_current_caixa(logged_client):
    """GET /api/sales traz caixa.open e a flag in_caixa por venda."""

    repository = CashRegisterRepository()
    open_reg = repository.get_open()
    if open_reg:
        repository.close_register(
            register_id=open_reg.id,
            closed_by="test",
            closed_at="2020-01-01 00:00:00",
            closing_amount=0,
            expected_amount=0,
        )
    repository.open_register(
        opened_by="test",
        opened_at="2020-01-01 00:00:00",
        opening_amount=0,
    )

    SaleRepository().insert_sale(date(2019, 1, 1), Decimal("10.00"), "antes")
    SaleRepository().insert_sale(date(2021, 1, 1), Decimal("20.00"), "depois")
    _make_order(name="PDV no caixa", price="5.00", qty=1, stock=10)

    payload = logged_client.get("/api/sales").get_json()
    assert payload["caixa"]["open"] is True
    assert payload["caixa"]["opened_at"] == "2020-01-01 00:00:00"

    manual_antes = next(
        s
        for s in payload["sales"]
        if s["kind"] == "manual" and s["date"] == "2019-01-01"
    )
    manual_depois = next(
        s
        for s in payload["sales"]
        if s["kind"] == "manual" and s["date"] == "2021-01-01"
    )
    pdv = next(
        s
        for s in payload["sales"]
        if s["kind"] == "pdv" and any(i["name"] == "PDV no caixa" for i in s["items"])
    )
    assert manual_antes["in_caixa"] is False
    assert manual_depois["in_caixa"] is True
    assert pdv["in_caixa"] is True

    repository.close_register(
        register_id=repository.get_open().id,
        closed_by="test",
        closed_at="2021-06-01 00:00:00",
        closing_amount=0,
        expected_amount=0,
    )
    closed = logged_client.get("/api/sales").get_json()
    assert closed["caixa"]["open"] is False
    assert all(not s["in_caixa"] for s in closed["sales"])


def test_sales_payload_assigns_caixa_sessions(logged_client):
    """Cada venda recebe caixa_id e o payload traz caixa_sessions."""

    repository = CashRegisterRepository()
    open_reg = repository.get_open()
    if open_reg:
        repository.close_register(
            register_id=open_reg.id,
            closed_by="test",
            closed_at="2015-01-01 00:00:00",
            closing_amount=0,
            expected_amount=0,
        )
    first = repository.open_register(
        opened_by="test", opened_at="2015-03-01 08:00:00", opening_amount=0
    )
    repository.close_register(
        register_id=first.id,
        closed_by="test",
        closed_at="2015-03-01 18:00:00",
        closing_amount=0,
        expected_amount=0,
    )
    second = repository.open_register(
        opened_by="test", opened_at="2015-03-02 08:00:00", opening_amount=0
    )

    SaleRepository().insert_sale(date(2015, 3, 1), Decimal("10.00"), "sessao1")
    SaleRepository().insert_sale(date(2015, 3, 2), Decimal("20.00"), "sessao2")

    payload = logged_client.get("/api/sales").get_json()

    session_ids = {s["id"] for s in payload["caixa_sessions"]}
    assert first.id in session_ids
    assert second.id in session_ids

    sale1 = next(s for s in payload["sales"] if s["obs"] == "sessao1")
    sale2 = next(s for s in payload["sales"] if s["obs"] == "sessao2")
    assert sale1["caixa_id"] == first.id
    assert sale2["caixa_id"] == second.id


def test_edit_manual_sale(logged_client):
    """PUT /api/sales/<id> edita valor, data e observações da venda avulsa."""

    token = _csrf(logged_client)
    SaleRepository().insert_sale(
        __import__("datetime").date(2026, 7, 10), Decimal("100.00"), "Antes"
    )
    created = logged_client.get("/api/sales").get_json()
    sale = next(s for s in created["sales"] if s["kind"] == "manual")

    response = logged_client.put(
        f"/api/sales/{sale['id']}",
        json={"date": "2026-07-12", "total": "150,50", "obs": "Depois"},
        headers={"X-CSRFToken": token},
    )

    assert response.status_code == 200
    sales = response.get_json()["sales"]
    edited = next(
        s for s in sales if s["kind"] == "manual" and s["date"] == "2026-07-12"
    )
    assert edited["total"] == 150.5
    assert edited["obs"] == "Depois"

    missing = logged_client.put(
        "/api/sales/999999",
        json={"date": "2026-07-12", "total": "10,00"},
        headers={"X-CSRFToken": token},
    )
    assert missing.status_code == 404


def test_cancel_order_restores_stock(logged_client):
    """POST /cancel marca o pedido como cancelado e devolve o estoque."""

    token = _csrf(logged_client)
    product, _method, order = _make_order(qty=3, stock=10)

    response = logged_client.post(
        f"/api/sales/orders/{order.id}/cancel", headers={"X-CSRFToken": token}
    )

    assert response.status_code == 200
    assert OrderRepository().get_order(order.id).cancelled is True  # permanece na lista
    updated = ProductRepository().get_product(product.id)
    assert updated.stock_quantity == 10  # estoque restaurado

    # cancelar de novo -> erro
    again = logged_client.post(
        f"/api/sales/orders/{order.id}/cancel", headers={"X-CSRFToken": token}
    )
    assert again.status_code == 400


def test_cancel_manual_sale_keeps_it_in_list(logged_client):
    """POST /sales/<id>/cancel marca a venda avulsa sem removê-la."""

    token = _csrf(logged_client)
    sale = SaleRepository().insert_sale(
        __import__("datetime").date(2026, 7, 15), Decimal("60.00"), "Cancelar"
    )

    response = logged_client.post(
        f"/api/sales/{sale.id}/cancel", headers={"X-CSRFToken": token}
    )

    assert response.status_code == 200
    sales = response.get_json()["sales"]
    cancelled = next(s for s in sales if s["kind"] == "manual" and s["id"] == sale.id)
    assert cancelled["cancelled"] is True

    # cancelar de novo -> erro
    again = logged_client.post(
        f"/api/sales/{sale.id}/cancel", headers={"X-CSRFToken": token}
    )
    assert again.status_code == 400


def test_cancelled_sales_excluded_from_periods(logged_client):
    """Venda cancelada sai dos totais mas permanece na lista."""

    token = _csrf(logged_client)
    before = logged_client.get("/api/sales").get_json()["periods"]["hoje"]["total"]

    product = ProductRepository().insert_product(
        name="Cancelada", price=Decimal("10.00"), stock_quantity=5
    )
    method = PaymentMethodRepository().get_active_methods()[0]
    order = OrderRepository().create_order([(product.id, 1)], method.id)

    with_order = logged_client.get("/api/sales").get_json()["periods"]["hoje"]["total"]
    assert with_order == before + 10.0

    logged_client.post(
        f"/api/sales/orders/{order.id}/cancel", headers={"X-CSRFToken": token}
    )

    data = logged_client.get("/api/sales").get_json()
    assert data["periods"]["hoje"]["total"] == before  # saiu dos totais
    assert next(s for s in data["sales"] if s["id"] == order.id)["cancelled"] is True


def test_edit_order_keeps_id_and_adjusts_stock(logged_client):
    """PUT /api/sales/orders/<id> edita itens mantendo o id e o estoque certo."""

    token = _csrf(logged_client)
    product, method, order = _make_order(qty=2, stock=10)

    response = logged_client.put(
        f"/api/sales/orders/{order.id}",
        json={
            "method_id": method.id,
            "items": [{"product_id": product.id, "quantity": 5}],
            "obs": "Editado",
        },
        headers={"X-CSRFToken": token},
    )

    assert response.status_code == 200
    sales = response.get_json()["sales"]
    edited = next(s for s in sales if s["kind"] == "pdv" and s["id"] == order.id)
    assert edited["total"] == 50.0  # 5 * 10
    assert edited["obs"] == "Editado"
    assert edited["items"][0]["quantity"] == 5
    updated = ProductRepository().get_product(product.id)
    assert updated.stock_quantity == 5  # 10 - (5 - 2)


def test_edit_order_preserves_unit_presentation(logged_client):
    """Editar item de apresentação mantém o preço/fator originais."""

    from billflux.infra.repository.product_unit_repository import (
        ProductUnitRepository,
    )

    token = _csrf(logged_client)
    product = ProductRepository().insert_product(
        name="Pack Edit", price=Decimal("3.99"), stock_quantity=100
    )
    ProductUnitRepository().upsert(
        product_id=product.id,
        name="Caixa c/ 15",
        factor=15,
        price=Decimal("45.99"),
        is_default=False,
    )
    method = PaymentMethodRepository().get_active_methods()[0]
    order = OrderRepository().create_order(
        [(product.id, 1, Decimal("45.99"), 15)], method.id
    )
    assert ProductRepository().get_product(product.id).stock_quantity == 85

    detail = logged_client.get(f"/api/sales/orders/{order.id}").get_json()["order"]
    assert detail["items"][0]["factor"] == 15
    assert detail["items"][0]["unit_price"] == 45.99

    response = logged_client.put(
        f"/api/sales/orders/{order.id}",
        json={
            "method_id": method.id,
            "items": [{"product_id": product.id, "quantity": 2}],
        },
        headers={"X-CSRFToken": token},
    )

    assert response.status_code == 200
    edited = next(
        s
        for s in response.get_json()["sales"]
        if s["kind"] == "pdv" and s["id"] == order.id
    )
    assert edited["total"] == 91.98  # 2 x 45,99 (mantém o preço da apresentação)
    updated = ProductRepository().get_product(product.id)
    assert updated.stock_quantity == 70  # 85 - 15


def test_edit_order_validation(logged_client):
    """PUT sem forma de pagamento, sem itens ou sem estoque devolve 400."""

    token = _csrf(logged_client)
    product, _method, order = _make_order(qty=1, stock=1)
    method = PaymentMethodRepository().get_active_methods()[0]

    no_method = logged_client.put(
        f"/api/sales/orders/{order.id}",
        json={"items": [{"product_id": product.id, "quantity": 1}]},
        headers={"X-CSRFToken": token},
    )
    assert no_method.status_code == 400

    no_items = logged_client.put(
        f"/api/sales/orders/{order.id}",
        json={"method_id": method.id, "items": []},
        headers={"X-CSRFToken": token},
    )
    assert no_items.status_code == 400

    # Aumenta para 5 mas só há 1 de estoque (1 já está no pedido).
    no_stock = logged_client.put(
        f"/api/sales/orders/{order.id}",
        json={
            "method_id": method.id,
            "items": [{"product_id": product.id, "quantity": 5}],
        },
        headers={"X-CSRFToken": token},
    )
    assert no_stock.status_code == 400


def test_manual_receipt(logged_client):
    """GET /api/sales/recibo/<id> devolve o recibo da venda avulsa."""

    sale = SaleRepository().insert_sale(
        __import__("datetime").date(2026, 7, 10), Decimal("80.00"), "Feira"
    )

    response = logged_client.get(f"/api/sales/recibo/{sale.id}")

    assert response.status_code == 200
    order = response.get_json()["order"]
    assert order["order_id"] == sale.id
    assert order["total"] == 80.0
    assert order["items"][0]["name"] == "Venda avulsa"
    assert order["items"][0]["subtotal"] == 80.0

    missing = logged_client.get("/api/sales/recibo/999999")
    assert missing.status_code == 404


def test_sales_list_includes_time_items_payment(logged_client):
    """A lista agora traz hora, itens e forma de pagamento."""

    product = ProductRepository().insert_product(
        name="Com Item", price=Decimal("4.00"), stock_quantity=5
    )
    method = PaymentMethodRepository().get_active_methods()[0]
    OrderRepository().create_order([(product.id, 2)], method.id)
    SaleRepository().insert_sale(date(2026, 7, 10), Decimal("80.00"), "Manual")

    response = logged_client.get("/api/sales")
    data = response.get_json()
    pdv = next(s for s in data["sales"] if s["kind"] == "pdv")
    assert pdv["payment"] == method.name
    assert pdv["time"] is not None
    assert any(i["name"] == "Com Item" and i["quantity"] == 2 for i in pdv["items"])
    manual = next(s for s in data["sales"] if s["kind"] == "manual")
    assert manual["items"] == []
    assert manual["time"] is None


def test_sales_pagination(logged_client):
    """Paginação server-side: LIMIT/OFFSET e metadados."""
    for i in range(5):
        SaleRepository().insert_sale(
            date(2026, 9, i + 1), Decimal("10.00"), f"Venda {i}"
        )

    page1 = logged_client.get("/api/sales?page=1&per_page=2").get_json()
    assert page1["pagination"] == {
        "page": 1,
        "per_page": 2,
        "total": 5,
        "pages": 3,
    }
    assert len(page1["sales"]) == 2

    page2 = logged_client.get("/api/sales?page=2&per_page=2").get_json()
    assert page2["pagination"]["page"] == 2
    assert len(page2["sales"]) == 2
    ids1 = {s["id"] for s in page1["sales"]}
    ids2 = {s["id"] for s in page2["sales"]}
    assert ids1.isdisjoint(ids2)

    page3 = logged_client.get("/api/sales?page=3&per_page=2").get_json()
    assert len(page3["sales"]) == 1


def test_sales_search_and_status_filter(logged_client):
    token = _csrf(logged_client)
    sale = SaleRepository().insert_sale(date(2026, 9, 10), Decimal("77.00"), "BuscaXYZ")

    found = logged_client.get("/api/sales?q=BuscaXYZ").get_json()
    assert any(x["obs"] == "BuscaXYZ" for x in found["sales"])

    counts = logged_client.get("/api/sales").get_json()["status_counts"]
    assert set(counts) == {"todas", "ativas", "canceladas"}

    logged_client.post(f"/api/sales/{sale.id}/cancel", headers={"X-CSRFToken": token})
    ativas = logged_client.get("/api/sales?status=ativas").get_json()
    canceladas = logged_client.get("/api/sales?status=canceladas").get_json()
    assert all(not x["cancelled"] for x in ativas["sales"])
    assert all(x["cancelled"] for x in canceladas["sales"])


def _edit(client, order, items, method_id, **extra):
    return client.put(
        f"/api/sales/orders/{order.id}",
        json={"method_id": method_id, "items": items, **extra},
        headers={"X-CSRFToken": _csrf(client)},
    )


def _order_with_box_and_unit(stock=100):
    """Venda com caixa (12 un. a R$ 45) e 2 unidades (R$ 5) do mesmo produto."""
    product = ProductRepository().insert_product(
        name="Cerveja", price=Decimal("5.00"), stock_quantity=stock
    )
    method = PaymentMethodRepository().get_active_methods()[0]
    order = OrderRepository().create_order(
        [(product.id, 1, Decimal("45.00"), 12), (product.id, 2, Decimal("5.00"), 1)],
        method.id,
    )
    return product, method, order


def _detail(client, order):
    return client.get(f"/api/sales/orders/{order.id}").get_json()["order"]


def _as_items(detail):
    return [
        {"id": i["id"], "product_id": i["product_id"], "quantity": i["quantity"]}
        for i in detail["items"]
    ]


def test_edit_order_same_product_in_two_presentations(logged_client):
    """Salvar sem mudar nada não pode alterar total, itens nem estoque."""
    product, method, order = _order_with_box_and_unit()
    before = _detail(logged_client, order)

    response = _edit(logged_client, order, _as_items(before), method.id)

    assert response.status_code == 200
    assert _detail(logged_client, order)["items"] == before["items"]
    assert OrderRepository().get_order(order.id).total == Decimal("55.00")
    assert ProductRepository().get_product(product.id).stock_quantity == 86


def test_edit_order_removes_only_the_chosen_presentation(logged_client):
    product, method, order = _order_with_box_and_unit()
    box, _unit = _as_items(_detail(logged_client, order))

    assert _edit(logged_client, order, [box], method.id).status_code == 200

    assert OrderRepository().get_order(order.id).total == Decimal("45.00")
    assert ProductRepository().get_product(product.id).stock_quantity == 88


def test_edit_order_new_line_uses_base_price(logged_client):
    """id null é linha nova: a unidade avulsa não vira mais uma caixa."""
    product = ProductRepository().insert_product(
        name="Suco", price=Decimal("5.00"), stock_quantity=100
    )
    method = PaymentMethodRepository().get_active_methods()[0]
    order = OrderRepository().create_order(
        [(product.id, 1, Decimal("45.00"), 12)], method.id
    )
    items = _as_items(_detail(logged_client, order))
    items.append({"id": None, "product_id": product.id, "quantity": 1})

    assert _edit(logged_client, order, items, method.id).status_code == 200

    assert OrderRepository().get_order(order.id).total == Decimal("50.00")
    assert ProductRepository().get_product(product.id).stock_quantity == 87


def test_edit_order_ambiguous_or_foreign_item_changes_nothing(logged_client):
    product, method, order = _order_with_box_and_unit()
    ambiguous = [{"product_id": product.id, "quantity": 1}]
    foreign = [{"id": 999999, "product_id": product.id, "quantity": 1}]

    for items in (ambiguous, foreign):
        assert _edit(logged_client, order, items, method.id).status_code == 400

    assert OrderRepository().get_order(order.id).total == Decimal("55.00")
    assert ProductRepository().get_product(product.id).stock_quantity == 86


def test_edit_order_with_negative_stock_keeps_working(logged_client):
    """O PDV vende sem estoque; editar sem aumentar itens deve ser possível."""
    _product, method, order = _order_with_box_and_unit(stock=0)
    items = _as_items(_detail(logged_client, order))

    response = _edit(logged_client, order, items, method.id, obs="ok")

    assert response.status_code == 200


def _split_order():
    product = ProductRepository().insert_product(
        name="Dividido", price=Decimal("30.00"), stock_quantity=10
    )
    first, second = PaymentMethodRepository().get_active_methods()[:2]
    payments = [(first.id, Decimal("10.00")), (second.id, Decimal("20.00"))]
    order = OrderRepository().create_order(
        [(product.id, 1)], first.id, payments=payments
    )
    return order, first, second, payments


def test_edit_order_preserves_split_payments(logged_client):
    order, first, _second, payments = _split_order()
    items = _as_items(_detail(logged_client, order))

    response = _edit(logged_client, order, items, first.id, obs="Só observação")

    assert response.status_code == 200
    assert OrderRepository().get_order_payments(order.id) == payments


def test_edit_order_split_needs_new_amounts_when_total_changes(logged_client):
    order, first, second, payments = _split_order()
    items = _as_items(_detail(logged_client, order))
    items[0]["quantity"] = 2

    refused = _edit(logged_client, order, items, first.id)
    assert refused.status_code == 400
    assert "dividido" in refused.get_json()["error"]
    assert OrderRepository().get_order_payments(order.id) == payments

    accepted = _edit(
        logged_client,
        order,
        items,
        first.id,
        payments=[
            {"method_id": first.id, "amount": "40.00"},
            {"method_id": second.id, "amount": "20.00"},
        ],
    )
    assert accepted.status_code == 200
    assert OrderRepository().get_order_payments(order.id) == [
        (first.id, Decimal("40.00")),
        (second.id, Decimal("20.00")),
    ]


def test_edit_order_keeps_partially_paid_credit(logged_client):
    """Editar só a observação não pode apagar o que o cliente já pagou."""
    from billflux.infra.entities.receivable import Receivable
    from billflux.infra.config.database import get_session
    from billflux.infra.repository.customer_repository import CustomerRepository
    from billflux.infra.repository.receivable_repository import ReceivableRepository
    from billflux.services.credit import ensure_fiado_method, register_order_credit

    customer = CustomerRepository().insert_customer(name="Cliente Fiado")
    product = ProductRepository().insert_product(
        name="Fiado", price=Decimal("30.00"), stock_quantity=10
    )
    fiado = ensure_fiado_method()
    order = OrderRepository().create_order(
        [(product.id, 1)], fiado.id, customer_id=customer.id
    )
    receivable = register_order_credit(order.id, customer.id)
    with get_session() as session:
        row = session.get(Receivable, receivable.id)
        row.paid_amount = Decimal("10.00")
        session.add(row)
        session.commit()

    items = _as_items(_detail(logged_client, order))
    assert _edit(logged_client, order, items, fiado.id, obs="x").status_code == 200

    current = ReceivableRepository().get_by_order(order.id)
    assert current.id == receivable.id
    assert current.cancelled is False
    assert current.paid_amount == Decimal("10.00")


def test_caixa_expected_discounts_change(logged_client):
    """R$ 50 recebidos numa venda de R$ 30: entraram R$ 30 no caixa."""
    product = ProductRepository().insert_product(
        name="Troco", price=Decimal("30.00"), stock_quantity=10
    )
    methods = {m.name: m.id for m in PaymentMethodRepository().get_active_methods()}
    cash, pix = methods["Dinheiro"], methods["PIX"]
    orders = OrderRepository()
    orders.create_order([(product.id, 1)], cash, payments=[(cash, Decimal("50"))])
    # dividido: o troco sai do dinheiro, não do PIX
    orders.create_order(
        [(product.id, 1)],
        cash,
        payments=[(cash, Decimal("20")), (pix, Decimal("15"))],
    )

    totals = CashRegisterRepository().compute_system_totals(
        "2020-01-01 00:00:00", "2099-01-01 00:00:00"
    )

    assert totals == {str(cash): 45.0, str(pix): 15.0}
