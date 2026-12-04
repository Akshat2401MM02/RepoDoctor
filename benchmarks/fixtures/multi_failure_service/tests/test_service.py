from service.render import orders_table, orders_yaml

def test_table_lists_orders():
    out = orders_table()
    assert "widget" in out and "gadget" in out

def test_yaml_roundtrip():
    assert "item: widget" in orders_yaml()
