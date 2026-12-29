"""Module for repository to Order (pedidos do PDV)"""

from datetime import date, datetime
from decimal import Decimal
from typing import List, Optional

from sqlmodel import select
from billflux.infra.config.database import get_session
from billflux.infra.entities.order import Order as OrderModel
from billflux.infra.entities.order_item import OrderItem as OrderItemModel
from billflux.infra.entities.order_payment import (
    OrderPayment as OrderPaymentModel,
)
from billflux.infra.entities.product import Product as ProductModel
from billflux.infra.entities.product_movement import (
    ProductMovement as ProductMovementModel,
)
from billflux.domain.models.orders import Order
from billflux.domain.models.order_items import OrderItem


class OrderRepository:
    """Order table data manipulation"""

    def create_order(
        self,
        items: List[tuple],
        payment_method_id: int,
        obs: Optional[str] = None,
        discount: Optional[Decimal] = None,
        payments: Optional[List[tuple]] = None,
        customer_id: Optional[int] = None,
        delivery: Optional[dict] = None,
    ) -> Order:
        """Cria um pedido de forma transacional: pedido + itens + baixa de estoque
        + log de movimentação. Levanta ValueError se um produto não existir ou
        estiver inativo (nada é persistido). O estoque pode ficar negativo
        (venda sem estoque é permitida). O desconto (em R$) é abatido do total.
        `payments` é uma lista de (payment_method_id, valor); se não informada,
        usa um único pagamento na forma indicada pelo total.
        Cada item é (product_id, quantidade) ou, opcionalmente,
        (product_id, quantidade, preço_unitário, fator). A quantidade/preço são
        da apresentação vendida e o fator converte pra unidades-base no estoque
        (ex.: 1 caixa a R$ 45,99 com fator 15). Sem o preço, usa o preço base do
        produto; sem o fator, assume 1."""

        session = get_session()
        try:
            with session:
                order = self._create_order_in_session(
                    session,
                    items,
                    payment_method_id,
                    obs=obs,
                    discount=discount,
                    payments=payments,
                    customer_id=customer_id,
                    delivery=delivery,
                    decrement_stock=True,
                )
                session.commit()
                session.refresh(order)
                return Order(**dict(order))
        finally:
            session.close()

    @staticmethod
    def _create_order_in_session(
        session,
        items: List[tuple],
        payment_method_id: int,
        obs: Optional[str] = None,
        discount: Optional[Decimal] = None,
        payments: Optional[List[tuple]] = None,
        customer_id: Optional[int] = None,
        delivery: Optional[dict] = None,
        *,
        decrement_stock: bool = True,
        allow_inactive: bool = False,
    ):
        """Cria o pedido dentro da transação do chamador (sem commit).
        Com `decrement_stock=False` não mexe no estoque (baixa já feita
        antes, ex.: comanda); com `allow_inactive=True` aceita produto
        inativo (mercadoria já entregue na comanda)."""

        products = []
        subtotal = Decimal("0")
        for entry in items:
            product_id = entry[0]
            quantity = entry[1]
            price_override = entry[2] if len(entry) > 2 else None
            factor = int(entry[3]) if len(entry) > 3 and entry[3] else 1
            if quantity <= 0:
                raise ValueError("Quantidade inválida.")
            if factor < 1:
                factor = 1
            product = session.get(ProductModel, product_id)
            if not product or (not allow_inactive and not product.active):
                raise ValueError("Produto não encontrado.")
            unit_price = (
                Decimal(str(price_override))
                if price_override is not None
                else product.price
            )
            products.append((product, quantity, unit_price, factor))
            subtotal += unit_price * quantity

        discount = discount or Decimal("0")
        delivery = delivery or {}
        try:
            delivery_fee = Decimal(str(delivery.get("fee") or 0))
        except (TypeError, ValueError):
            raise ValueError("Taxa de entrega inválida.")
        if delivery_fee < 0:
            raise ValueError("Taxa de entrega inválida.")
        total = subtotal - discount + delivery_fee
        if total < 0:
            total = Decimal("0")

        payments = OrderRepository._normalize_payments(
            session, payments, payment_method_id, total
        )

        order = OrderModel(
            total=total,
            payment_method_id=payments[0][0],
            obs=obs,
            discount=discount or None,
            customer_id=customer_id,
            delivery_name=delivery.get("name"),
            delivery_phone=delivery.get("phone"),
            delivery_address=delivery.get("address"),
            delivery_fee=delivery_fee or None,
        )
        session.add(order)
        session.flush()

        OrderRepository._insert_payments(session, order.id, payments)

        for product, quantity, unit_price, factor in products:
            session.add(
                OrderItemModel(
                    order_id=order.id,
                    product_id=product.id,
                    quantity=quantity,
                    unit_price=unit_price,
                    factor=factor,
                )
            )
            if decrement_stock:
                base_quantity = quantity * factor
                product.stock_quantity -= base_quantity
                session.add(product)
                session.add(
                    ProductMovementModel(
                        product_id=product.id,
                        movement_type="saida",
                        quantity=base_quantity,
                        obs=f"Venda #{order.id}",
                    )
                )
        return order

    def get_orders(self) -> List[Order]:
        """Returns all orders, newest first."""

        session = get_session()
        try:
            with session:
                sql = select(OrderModel).order_by(OrderModel.created_at.desc())
                orders = session.exec(sql).all()
                return [Order(**dict(order)) for order in orders]
        finally:
            session.close()

    def get_orders_by_customer(self, customer_id: int) -> List[Order]:
        """Returns orders for a specific customer, newest first."""

        session = get_session()
        try:
            with session:
                sql = (
                    select(OrderModel)
                    .where(OrderModel.customer_id == customer_id)
                    .order_by(OrderModel.created_at.desc())
                )
                orders = session.exec(sql).all()
                return [Order(**dict(order)) for order in orders]
        finally:
            session.close()

    def get_orders_by_date(self, day: date) -> List[Order]:
        """Returns the orders of a specific day."""

        start = datetime.combine(day, datetime.min.time())
        end = datetime.combine(day, datetime.max.time())
        session = get_session()
        try:
            with session:
                sql = (
                    select(OrderModel)
                    .where(
                        OrderModel.created_at >= start,
                        OrderModel.created_at <= end,
                    )
                    .order_by(OrderModel.created_at.desc())
                )
                orders = session.exec(sql).all()
                return [Order(**dict(order)) for order in orders]
        finally:
            session.close()

    def get_order(self, order_id: int) -> Optional[Order]:
        """Returns an order by its id."""

        session = get_session()
        try:
            with session:
                order = session.get(OrderModel, order_id)
                return Order(**dict(order)) if order else None
        finally:
            session.close()

    def get_order_items(self, order_id: int) -> List[OrderItem]:
        """Returns the items of an order."""

        session = get_session()
        try:
            with session:
                sql = select(OrderItemModel).where(OrderItemModel.order_id == order_id)
                items = session.exec(sql).all()
                return [OrderItem(**dict(item)) for item in items]
        finally:
            session.close()

    def get_order_payments(self, order_id: int) -> List[tuple]:
        """Returns the payments (method_id, amount) of an order."""

        session = get_session()
        try:
            with session:
                sql = select(OrderPaymentModel).where(
                    OrderPaymentModel.order_id == order_id
                )
                payments = session.exec(sql).all()
                return [(p.payment_method_id, p.amount) for p in payments]
        finally:
            session.close()

    @staticmethod
    def _normalize_payments(session, payments, payment_method_id, total):
        """Valida a lista de pagamentos (method_id, valor) e a usa, ou cria um
        único pagamento na forma indicada pelo total."""

        from billflux.infra.entities.payment_method import (
            PaymentMethod as PaymentMethodModel,
        )

        if payments is None:
            payments = [(payment_method_id, total)]

        normalized = []
        received = Decimal("0")
        for method_id, amount in payments:
            method = session.get(PaymentMethodModel, method_id)
            if not method or not method.active:
                raise ValueError("Forma de pagamento inválida.")
            amount = Decimal(str(amount))
            if amount <= 0:
                raise ValueError("Valor de pagamento inválido.")
            normalized.append((method_id, amount))
            received += amount

        if received < total:
            raise ValueError("Valores de pagamento insuficientes.")
        return normalized

    @staticmethod
    def _insert_payments(session, order_id, payments):
        for method_id, amount in payments:
            session.add(
                OrderPaymentModel(
                    order_id=order_id,
                    payment_method_id=method_id,
                    amount=amount,
                )
            )

    def _replace_payments(self, session, order_id, payments):
        old = session.exec(
            select(OrderPaymentModel).where(OrderPaymentModel.order_id == order_id)
        ).all()
        for payment in old:
            session.delete(payment)
        self._insert_payments(session, order_id, payments)

    def cancel_order(self, order_id: int) -> bool:
        """Cancela um pedido mantendo-o na lista: marca como cancelado e
        restaura o estoque dos itens com movimentação de entrada.

        Devolve False se o pedido não existe ou já está cancelado."""

        session = get_session()
        try:
            with session:
                order = session.get(OrderModel, order_id)
                if not order or order.cancelled:
                    return False
                order.cancelled = True
                session.add(order)
                order_items = session.exec(
                    select(OrderItemModel).where(OrderItemModel.order_id == order_id)
                ).all()
                for item in order_items:
                    product = session.get(ProductModel, item.product_id)
                    if product:
                        base_quantity = item.quantity * (item.factor or 1)
                        product.stock_quantity += base_quantity
                        session.add(product)
                        session.add(
                            ProductMovementModel(
                                product_id=item.product_id,
                                movement_type="entrada",
                                quantity=base_quantity,
                                obs=f"Venda #{order_id} cancelada",
                            )
                        )
                session.commit()
                return True
        finally:
            session.close()

    @staticmethod
    def _match_order_item(old_items, kept_ids, entry):
        """Linha existente do pedido que `entry` edita (None = linha nova)."""

        product_id = entry[0]
        rows = [row for row in old_items if row.product_id == product_id]
        if len(entry) > 2:
            if entry[2] is None:
                return None
            for row in rows:
                if row.id == entry[2] and row.id not in kept_ids:
                    return row
            raise ValueError("Item da venda não encontrado. Reabra a edição.")
        if len(rows) > 1:
            raise ValueError(
                "O produto aparece em mais de uma apresentação nesta venda. "
                "Atualize a página e edite novamente."
            )
        return rows[0] if rows and rows[0].id not in kept_ids else None

    @staticmethod
    def _is_split(session, order_id) -> bool:
        rows = session.exec(
            select(OrderPaymentModel.id).where(OrderPaymentModel.order_id == order_id)
        ).all()
        return len(rows) > 1

    def update_order(
        self,
        order_id: int,
        items: List[tuple],
        payment_method_id: int,
        obs: Optional[str] = None,
        discount: Optional[Decimal] = None,
        payments: Optional[List[tuple]] = None,
    ) -> Order:
        """Atualiza um pedido de forma transacional, mantendo o mesmo id.

        Valida os itens novos, devolve o estoque do que saiu/reduziu e baixa o
        estoque do que entrou/aumentou, registrando as movimentações. Levanta
        ValueError se um produto não existir, estiver inativo ou sem estoque
        (nada é persistido). O desconto (em R$) é abatido do total; se não
        informado, mantém o desconto atual.

        Cada item é (product_id, quantidade, id_da_linha), com id None para
        linha nova. A forma curta (product_id, quantidade) casa pelo produto e
        só vale quando ele tem uma única linha no pedido.

        Sem `payments`, manter a mesma forma e o mesmo total preserva os
        pagamentos gravados (divisão e valor recebido)."""

        session = get_session()
        try:
            with session:
                order = session.get(OrderModel, order_id)
                if not order:
                    raise ValueError("Pedido não encontrado.")
                if order.cancelled:
                    raise ValueError("Venda cancelada não pode ser editada.")

                old_items = session.exec(
                    select(OrderItemModel)
                    .where(OrderItemModel.order_id == order_id)
                    .order_by(OrderItemModel.id)
                ).all()

                # Resolve cada linha: mantém o snapshot de preço/fator de quem
                # já estava no pedido e usa o preço base nas linhas novas.
                products = {}
                base_delta = {}
                kept_ids = set()
                subtotal = Decimal("0")
                for entry in items:
                    product_id, quantity = entry[0], entry[1]
                    if quantity <= 0:
                        raise ValueError("Quantidade inválida.")
                    product = session.get(ProductModel, product_id)
                    if not product or not product.active:
                        raise ValueError("Produto não encontrado.")
                    products[product_id] = product

                    row = self._match_order_item(old_items, kept_ids, entry)
                    if row:
                        kept_ids.add(row.id)
                        old_base = row.quantity * (row.factor or 1)
                        row.quantity = quantity
                    else:
                        old_base = 0
                        row = OrderItemModel(
                            order_id=order_id,
                            product_id=product_id,
                            quantity=quantity,
                            unit_price=product.price,
                            factor=1,
                        )
                    session.add(row)
                    new_base = quantity * (row.factor or 1)
                    base_delta[product_id] = (
                        base_delta.get(product_id, 0) + new_base - old_base
                    )
                    subtotal += row.unit_price * quantity

                # Linhas que saíram do pedido: devolve o estoque e remove.
                for row in old_items:
                    if row.id in kept_ids:
                        continue
                    product_id = row.product_id
                    if product_id not in products:
                        products[product_id] = session.get(ProductModel, product_id)
                    base_delta[product_id] = base_delta.get(
                        product_id, 0
                    ) - row.quantity * (row.factor or 1)
                    session.delete(row)

                # O delta é por produto: linhas do mesmo produto (caixa e
                # unidade) dividem o mesmo estoque.
                for product_id, delta in base_delta.items():
                    product = products[product_id]
                    if not delta or not product:
                        continue
                    if delta > 0 and delta > product.stock_quantity:
                        raise ValueError(f"Estoque insuficiente para {product.name}.")
                    product.stock_quantity -= delta
                    session.add(product)
                    session.add(
                        ProductMovementModel(
                            product_id=product_id,
                            movement_type="saida" if delta > 0 else "entrada",
                            quantity=abs(delta),
                            obs=f"Venda #{order_id} editada",
                        )
                    )

                if discount is None:
                    discount = order.discount or Decimal("0")
                delivery_fee = Decimal(str(order.delivery_fee or 0))
                final_total = subtotal - discount + delivery_fee
                if final_total < 0:
                    final_total = Decimal("0")
                if payments is None and payment_method_id == order.payment_method_id:
                    keep = final_total == order.total
                    if not keep and self._is_split(session, order_id):
                        raise ValueError(
                            "Venda com pagamento dividido: informe o valor de "
                            "cada forma de pagamento."
                        )
                else:
                    keep = False
                if not keep:
                    payments = self._normalize_payments(
                        session, payments, payment_method_id, final_total
                    )
                    self._replace_payments(session, order_id, payments)
                    order.payment_method_id = payments[0][0]
                order.total = final_total
                order.discount = discount or None
                order.obs = obs
                session.add(order)
                session.commit()
                session.refresh(order)
                return Order(**dict(order))
        finally:
            session.close()
