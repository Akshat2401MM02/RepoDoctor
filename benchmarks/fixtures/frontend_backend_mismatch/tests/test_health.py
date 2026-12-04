from backend.server import health_payload

def test_health():
    assert health_payload()["status"] == "ok"
