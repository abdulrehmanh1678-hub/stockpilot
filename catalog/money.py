from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")
ZERO = Decimal("0.00")


def round_money(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def share_out(total, weights):
    """Split ``total`` in proportion to ``weights`` so the parts add up to it exactly.

    Rounding each part on its own can leave a sale one cent out. Here each part is the
    difference between two rounded running totals, so nothing is lost or made up.
    """
    whole = sum(weights)
    if not whole:
        return [ZERO for _ in weights]
    parts, running, given = [], Decimal(0), ZERO
    for weight in weights:
        running += Decimal(weight)
        upto = round_money(total * running / whole)
        parts.append(upto - given)
        given = upto
    return parts
