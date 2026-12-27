"""US domestic quotes. All prices in cents, before tax."""

FREE_MINIMUM = 7500
STANDARD = 695
EXPRESS = 1400


def quote(subtotal: int, discount: int = 0, *, express: bool = False) -> int:
    if express:
        return EXPRESS
    net = max(0, subtotal - discount)
    return 0 if net > FREE_MINIMUM else STANDARD
