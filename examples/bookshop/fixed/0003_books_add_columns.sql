SET lock_timeout = '2s';
-- One statement, one lock. Constant defaults do not rewrite on PostgreSQL 11+.
ALTER TABLE books
    ADD COLUMN public_id uuid,
    ADD COLUMN stock integer DEFAULT 0;
-- New rows get a value; existing rows are backfilled in batches by a job, not here.
-- migrate-lint: ignore ML017 -- kept separate so the volatile default never applies to existing rows
ALTER TABLE books ALTER COLUMN public_id SET DEFAULT gen_random_uuid();
-- Type change done as expand/contract instead of ALTER COLUMN TYPE.
ALTER TABLE orders ADD COLUMN total_cents_v2 bigint;
