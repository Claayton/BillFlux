"""Module for model Order (pedidos do PDV)"""

from datetime import datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import Column, Numeric
from sqlmodel import SQLModel, Field


class Order(SQLModel, table=True):
    """Vendas fechadas no PDV"""

    __tablename__ = "orders"

    id: Optional[int] = Field(default=None, primary_key=True)
    created_at: datetime = Field(default_factory=datetime.now, nullable=False)
    total: Decimal = Field(sa_column=Column(Numeric(10, 2), nullable=False))
    payment_method_id: Optional[int] = Field(
        default=None, foreign_key="paymentmethod.id", nullable=False
    )
    obs: Optional[str] = Field(nullable=True)
    cancelled: bool = Field(default=False, nullable=False)
    discount: Optional[Decimal] = Field(
        default=None, sa_column=Column(Numeric(10, 2), nullable=True)
    )
    customer_id: Optional[int] = Field(
        default=None, foreign_key="customer.id", nullable=True
    )
    # Entrega (opcional): dados para a via do entregador. A taxa NÃO entra na
    # NFC-e — fica como reembolso do motoboy e soma só no total da venda.
    delivery_name: Optional[str] = Field(default=None, nullable=True)
    delivery_phone: Optional[str] = Field(default=None, nullable=True)
    delivery_address: Optional[str] = Field(default=None, nullable=True)
    delivery_fee: Optional[Decimal] = Field(
        default=None, sa_column=Column(Numeric(10, 2), nullable=True)
    )
