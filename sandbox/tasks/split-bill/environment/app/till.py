"""Splitting a restaurant bill. All amounts are whole cents."""


def split_bill(total: int, guests: int) -> list[int]:
    """Each guest's share of `total`."""
    if guests < 1:
        raise ValueError("at least one guest must pay")
    return [round(total / guests)] * guests


def with_tip(total: int, percent: int) -> int:
    return total + (total * percent + 50) // 100
