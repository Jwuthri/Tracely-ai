-- Ingestion polls for the latest non-sample span per agent. Avoid decompressing
-- every span's metadata on each refresh. Old parts compute this on read until merged.
ALTER TABLE events
    ADD COLUMN IF NOT EXISTS is_sample UInt8 MATERIALIZED
        (env IN ('demo', 'sample') OR lower(metadata['tracely.sample']) IN ('true', '1'))
