-- When, and to which account, a live publication may have been sent.
--
-- The daily limit belongs to the destination account and counts sends, but an attempt only recorded when it was
-- created and which provider it used. Both columns are written in the transaction that commits EXECUTING, before the
-- provider is called, so a row with sent_at is one that may have had an effect. Dry runs leave both null.
-- Existing rows need no backfill: production has never been able to publish live.
alter table amc.publication_attempts add column if not exists destination_ref text;
alter table amc.publication_attempts add column if not exists sent_at timestamptz;

create index if not exists idx_amc_publication_attempts_account_window
    on amc.publication_attempts (provider, destination_ref, sent_at)
    where sent_at is not null;
