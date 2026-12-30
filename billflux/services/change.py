"""Regras do troco: quanto do valor recebido voltou para o cliente.

`order_payments.amount` guarda o valor RECEBIDO (ex.: nota de R$ 50 numa
compra de R$ 30). O que entrou de fato é o recebido menos o troco.
"""

from decimal import Decimal
from typing import Iterable, List, Optional, Set, Tuple

from billflux.services.text_normalize import strip_accents

CASH_NAME = "dinheiro"


def is_cash_name(name: Optional[str]) -> bool:
    """True se o nome da forma de pagamento identifica dinheiro."""
    return strip_accents(name or "").strip().lower() == CASH_NAME


def split_change(
    payments: Iterable[Tuple[int, Decimal]],
    total: Decimal,
    cash_method_ids: Set[int],
) -> List[Tuple[int, Decimal, Decimal]]:
    """Distribui o troco de uma venda: [(method_id, recebido, troco)].

    O troco sai do dinheiro; só o que exceder o dinheiro recebido é abatido
    das outras formas. Assim, recebido − troco sempre soma o total."""

    rows = [(mid, Decimal(str(amount or 0))) for mid, amount in payments]
    remaining = sum((amount for _, amount in rows), Decimal("0")) - Decimal(str(total))
    changes = [Decimal("0")] * len(rows)
    # sort estável: dinheiro primeiro, demais formas depois
    order = sorted(range(len(rows)), key=lambda i: rows[i][0] not in cash_method_ids)
    for index in order:
        if remaining <= 0:
            break
        take = min(rows[index][1], remaining)
        changes[index] = take
        remaining -= take
    return [(mid, amount, changes[i]) for i, (mid, amount) in enumerate(rows)]
