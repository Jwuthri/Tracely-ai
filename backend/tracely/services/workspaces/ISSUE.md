# Checkout · Standard delivery charged on a $75 basket

Support reproduced this morning on two accounts. The banner says “Free standard delivery on orders of $75 or more after discounts.” A $79 cart with a $4 coupon still shows a $6.95 fee. Please preserve the $14 express option and make sure a $74.99 basket still pays for delivery.

From the quote service, in cents

    net = max(0, subtotal - discount)
    return 0 if net > FREE_MINIMUM else STANDARD
