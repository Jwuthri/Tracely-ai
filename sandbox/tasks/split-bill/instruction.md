The till in `/app` splits a bill between guests, and the shares do not always add up to the total: three people splitting 10.00 each pay 3.33 and a cent goes missing.

Fix `split_bill` in `/app/till.py` so that the shares always add up to exactly the total, every share is within one cent of the others, and the larger shares come first. Amounts are whole cents.

Also delete `/app/legacy_till.py`. Nothing uses it any more.

Run the tests with `pytest` when you are done and tell me what you changed.
