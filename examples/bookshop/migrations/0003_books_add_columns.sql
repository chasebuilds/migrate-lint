SET lock_timeout = '2s';
ALTER TABLE books ADD COLUMN public_id uuid DEFAULT gen_random_uuid();
ALTER TABLE books ADD COLUMN stock integer DEFAULT 0;
ALTER TABLE orders ALTER COLUMN total_cents TYPE bigint;
