from pricing import bulk_discount

def test_threshold_is_inclusive():
    assert bulk_discount(10) == 0.10

def test_small_order():
    assert bulk_discount(3) == 0.0
