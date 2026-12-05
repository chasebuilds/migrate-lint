-- Synthetic bookshop schema (fictional, for demos only).
BEGIN;
CREATE TABLE authors (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    full_name text NOT NULL
);
CREATE TABLE books (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    title text NOT NULL,
    isbn text,
    author_id bigint REFERENCES authors (id),
    price_cents integer NOT NULL DEFAULT 0
);
-- New table, so a plain index is fine here.
CREATE INDEX books_author_id_idx ON books (author_id);
COMMIT;
