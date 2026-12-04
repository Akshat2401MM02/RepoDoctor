from inventory import render

def test_render_has_headers():
    out = render({"apples": 3})
    assert "item" in out and "apples" in out
