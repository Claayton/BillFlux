"""Monta o DTO fiscal a partir de uma venda do PDV."""

import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Dict, Optional

from billflux.services.change import is_cash_name, split_change
from billflux.services.credit import is_fiado_name
from billflux.services.fiscal.base import (
    FiscalCustomer,
    FiscalItem,
    FiscalPayment,
    FiscalRequest,
    FiscalValidationError,
)
from billflux.services.fiscal.ncm import is_valid_ncm
from billflux.services.text_normalize import strip_accents

#: Fuso de Brasília/Paraná (sem horário de verão desde 2019).
BRT = timezone(timedelta(hours=-3))

DEFAULT_CFOP = "5102"
DEFAULT_CFOP_ST = "5405"
DEFAULT_CSOSN = "102"
DEFAULT_CST = "00"
DEFAULT_ORIGIN = 0
DEFAULT_UNIT = "UN"

ST_TAX_CODES = {"201", "202", "203", "500", "900", "10", "30", "60", "70", "90"}

PAYMENT_CODES = {
    "dinheiro": "01",
    "cheque": "02",
    "cartao de credito": "03",
    "cartao credito": "03",
    "credito": "03",
    "cartao de debito": "04",
    "cartao debito": "04",
    "debito": "04",
    "cartao da loja": "05",
    "vale alimentacao": "10",
    "vale refeicao": "11",
    "vr": "11",
    "va": "11",
    "vr/va": "11",
    "vale combustivel": "13",
    "boleto": "15",
    "deposito": "16",
    "deposito bancario": "16",
    "pix dinamico": "17",
    "transferencia": "18",
    "transferencia bancaria": "18",
    "ted": "18",
    "doc": "18",
    "pix": "20",
    "credito em loja": "21",
    "fiado": "99",
    "crediario": "99",
}


def normalize_name(value: Optional[str]) -> str:
    return re.sub(r"\s+", " ", strip_accents(value or "").strip().lower())


def payment_code(name: Optional[str]) -> str:
    return PAYMENT_CODES.get(normalize_name(name), "99")


def only_digits(value: Optional[str]) -> str:
    return re.sub(r"\D", "", str(value or ""))


def valid_gtin(value: Optional[str]) -> Optional[str]:
    """Devolve o GTIN quando o dígito verificador confere; senão None."""

    digits = only_digits(value)
    if len(digits) not in (8, 12, 13, 14):
        return None
    body, check = digits[:-1], int(digits[-1])
    total = 0
    for index, char in enumerate(reversed(body)):
        total += int(char) * (3 if index % 2 == 0 else 1)
    return digits if (10 - total % 10) % 10 == check else None


def default_emission_time() -> datetime:
    return datetime.now(BRT)


def _without_delivery_fee(payment_rows, fee: Decimal):
    """Abate a taxa de entrega dos pagamentos (a nota cobre só os produtos).

    Cada linha é (method_id, recebido, troco); só o líquido pode ser abatido,
    para o troco nunca passar do valor recebido."""
    remaining = fee
    rows = []
    for method_id, amount, change in reversed(payment_rows):
        take = max(Decimal("0"), min(amount - change, remaining))
        amount -= take
        remaining -= take
        if amount > 0:
            rows.append((method_id, amount, change))
    rows.reverse()
    return rows


def build_request(
    order,
    items,
    products: Dict[int, object],
    methods: Dict[int, object],
    customer: Optional[object],
    config,
    payment_rows: Optional[list] = None,
    emitted_at: Optional[datetime] = None,
) -> FiscalRequest:
    """Valida a venda e devolve a nota pronta para o provedor.

    Somente o NCM bloqueia a emissão: CFOP/CSOSN/origem/unidade têm padrões.
    """

    missing_ncm = []
    invalid_ncm = []
    fiscal_items = []

    for item in items:
        product = products.get(item.product_id)
        if product is None:
            raise FiscalValidationError(
                "Há um item da venda cujo produto não existe mais."
            )

        ncm = only_digits(getattr(product, "ncm", ""))
        if len(ncm) != 8:
            missing_ncm.append(product.name)
            continue
        if not is_valid_ncm(ncm):
            invalid_ncm.append(f"{product.name} ({ncm})")
            continue

        quantity = Decimal(str(item.quantity or 0))
        unit_price = Decimal(str(item.unit_price or 0))

        if config.crt in ("1", "4"):
            tax_code = only_digits(getattr(product, "csosn", "")) or DEFAULT_CSOSN
            csosn, cst = tax_code, ""
        else:
            tax_code = only_digits(getattr(product, "cst", "")) or DEFAULT_CST
            csosn, cst = "", tax_code

        cfop = only_digits(getattr(product, "cfop", ""))
        if len(cfop) != 4:
            cfop = DEFAULT_CFOP_ST if tax_code in ST_TAX_CODES else DEFAULT_CFOP

        unit = (getattr(product, "fiscal_unit", "") or DEFAULT_UNIT).strip().upper()
        if not unit or len(unit) > 6:
            unit = DEFAULT_UNIT

        cest = only_digits(getattr(product, "cest", ""))
        origin = int(getattr(product, "origem", DEFAULT_ORIGIN) or DEFAULT_ORIGIN)
        if origin < 0 or origin > 8:
            origin = DEFAULT_ORIGIN

        fiscal_items.append(
            FiscalItem(
                code=str(product.id),
                description=product.name,
                quantity=quantity,
                unit_price=unit_price,
                total=(unit_price * quantity).quantize(Decimal("0.01")),
                ncm=ncm,
                cfop=cfop,
                unit=unit,
                ean=valid_gtin(getattr(product, "barcode", "")) or "SEM GTIN",
                cest=cest if len(cest) == 7 else "",
                csosn=csosn,
                cst=cst,
                origin=origin,
            )
        )

    if missing_ncm:
        names = ", ".join(missing_ncm)
        raise FiscalValidationError(
            f"Produtos sem NCM não podem ser emitidos: {names}."
        )
    if invalid_ncm:
        names = ", ".join(invalid_ncm)
        raise FiscalValidationError(
            f"Produtos com NCM inválido não podem ser emitidos: {names}. "
            "Corrija o NCM na aba Fiscal do produto."
        )
    if not fiscal_items:
        raise FiscalValidationError("A venda não possui itens para emitir.")

    subtotal = sum((item.total for item in fiscal_items), Decimal("0"))
    discount = Decimal(str(order.discount or 0))
    if discount < 0:
        discount = Decimal("0")
    if discount > subtotal:
        discount = subtotal

    # A taxa de entrega é reembolso do entregador: fica fora da NFC-e. O total
    # da nota é o dos produtos/desconto, e os pagamentos são abatidos na mesma
    # medida para a SEFAZ não recusar por divergência de valor.
    delivery_fee = Decimal(str(getattr(order, "delivery_fee", 0) or 0))
    if delivery_fee < 0:
        delivery_fee = Decimal("0")
    fiscal_total = Decimal(str(order.total or 0)) - delivery_fee
    if fiscal_total < 0:
        fiscal_total = Decimal("0")

    if not payment_rows:
        payment_rows = [(order.payment_method_id, fiscal_total, Decimal("0"))]
    else:
        cash_ids = {mid for mid, method in methods.items() if is_cash_name(method.name)}
        payment_rows = split_change(payment_rows, order.total or 0, cash_ids)
        if delivery_fee > 0:
            payment_rows = _without_delivery_fee(payment_rows, delivery_fee)

    payments = []
    for method_id, amount, change in payment_rows:
        method = methods.get(method_id)
        name = method.name if method else ""
        payments.append(
            FiscalPayment(
                code=payment_code(name),
                amount=Decimal(str(amount or 0)),
                change=change,
                description=name if payment_code(name) == "99" else "",
                at_sight=not is_fiado_name(name),
            )
        )

    recipient = None
    if customer is not None:
        document = only_digits(getattr(customer, "cpf_cnpj", ""))
        if len(document) in (11, 14):
            recipient = FiscalCustomer(
                name=customer.name or "Consumidor final",
                document=document,
                email=(customer.email or "").strip(),
                phone=only_digits(customer.phone),
            )

    return FiscalRequest(
        order_id=order.id,
        identifier=f"VENDA-{order.id}",
        environment=config.environment,
        emitted_at=emitted_at or default_emission_time(),
        items=fiscal_items,
        payments=payments,
        total=fiscal_total,
        discount=discount,
        customer=recipient,
        notes=(order.obs or "").strip(),
    )
