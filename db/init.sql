-- Runs once, when the database is created. To start over: docker compose down -v
CREATE TABLE products (
    id          SERIAL PRIMARY KEY,
    name        TEXT    NOT NULL,
    price_cents INTEGER NOT NULL CHECK (price_cents > 0),
    stock       INTEGER NOT NULL CHECK (stock >= 0)
);

CREATE TABLE orders (
    id          SERIAL PRIMARY KEY,
    product_id  INTEGER     NOT NULL REFERENCES products (id),
    quantity    INTEGER     NOT NULL CHECK (quantity > 0),
    total_cents INTEGER     NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO products (name, price_cents, stock) VALUES
    ('Mechanical keyboard', 8999, 1000),
    ('Wireless mouse',      3499, 1000),
    ('USB-C hub',           4999, 1000),
    ('Collector''s mug',    1999, 0);     -- sold out on purpose, so we can test that case
