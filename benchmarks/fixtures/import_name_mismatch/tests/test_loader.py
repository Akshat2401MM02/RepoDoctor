from settings_loader import load

def test_load_yaml_and_compute_expiry():
    cfg = load("name: demo\nmonths: 2\n")
    assert cfg["name"] == "demo"
    assert cfg["expires"].month == 3
