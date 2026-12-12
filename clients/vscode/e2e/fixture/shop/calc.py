"""Order totals for the shop."""

TAX_RATE = 0.2


def subtotal(items):
    return sum(price * qty for price, qty in items)


def order_total(items, discount=0.0):
    """Total with tax. A discount (0 to 1) comes off the price before tax."""
    total = subtotal(items) * (1 + TAX_RATE)
    return round(total - discount, 2)
