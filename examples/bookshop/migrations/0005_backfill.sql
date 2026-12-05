BEGIN;
SET LOCAL lock_timeout = '2s';
ALTER TABLE reviews ADD COLUMN verified boolean;
UPDATE reviews SET verified = false;
COMMIT;
