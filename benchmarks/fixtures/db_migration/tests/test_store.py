from store.db import count_users, top_product

def test_seeded_users():
    assert count_users() == 2

def test_top_product():
    assert top_product() == "monitor"
