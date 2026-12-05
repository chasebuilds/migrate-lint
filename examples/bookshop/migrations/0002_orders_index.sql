-- Orders already has millions of rows in production.
CREATE INDEX orders_placed_at_idx ON orders (placed_at);
