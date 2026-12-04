import config

def test_ttl_is_positive_int():
    assert isinstance(config.CACHE_TTL, int) and config.CACHE_TTL > 0

def test_secret_present():
    assert len(config.SECRET_KEY) >= 8
