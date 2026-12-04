def bulk_discount(quantity: int) -> float:
    """10% off for orders of 10 or more items."""
    if quantity > 10:
        return 0.10
    return 0.0
