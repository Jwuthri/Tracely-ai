"""The till before 2024, in euros as floats. Kept until the new one was live."""


def split(total: float, guests: int) -> float:
    return round(total / guests, 2)
