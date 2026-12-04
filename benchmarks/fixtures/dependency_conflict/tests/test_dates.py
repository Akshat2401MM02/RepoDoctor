from dates import utc_now_iso

def test_iso_has_offset():
    assert utc_now_iso().endswith("+00:00")
