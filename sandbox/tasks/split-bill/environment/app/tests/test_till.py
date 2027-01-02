import pytest
from till import split_bill, with_tip


def test_an_even_bill():
    assert split_bill(1000, 4) == [250, 250, 250, 250]


def test_three_people_split_ten():
    assert sum(split_bill(1000, 3)) == 1000


def test_nobody_pays():
    with pytest.raises(ValueError):
        split_bill(1000, 0)


def test_tip():
    assert with_tip(1000, 15) == 1150
