CREATE TABLE IF NOT EXISTS orders (id INTEGER PRIMARY KEY, item TEXT NOT NULL, qty INTEGER NOT NULL);
INSERT OR IGNORE INTO orders (id, item, qty) VALUES (1, 'widget', 3), (2, 'gadget', 5);
