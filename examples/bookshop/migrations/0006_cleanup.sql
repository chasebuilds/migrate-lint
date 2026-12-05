SET lock_timeout = '2s';
-- migrate-lint: ignore ML011 -- column unused since release 41, removed from the ORM in release 42
ALTER TABLE customers DROP COLUMN fax_number;
ALTER TABLE shipments RENAME COLUMN tracking_no TO tracking_number;
BEGIN;
CREATE INDEX CONCURRENTLY reviews_book_id_idx ON reviews (book_id);
COMMIT;
