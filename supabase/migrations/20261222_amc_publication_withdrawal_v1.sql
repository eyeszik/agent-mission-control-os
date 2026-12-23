-- Withdrawing a published post.
--
-- An attempt gains three states: WITHDRAWING is committed before the provider is asked, WITHDRAWN is written only
-- after a read-back no longer finds the post, and WITHDRAWAL_UNCERTAIN means nobody could tell. The read-back is kept
-- as a 'withdrawal' receipt, and the work itself is a WITHDRAW row in the one scheduler table, so a worker that dies
-- is recovered like any other. Every existing row already satisfies the wider checks.
alter table amc.scheduled_jobs drop constraint if exists scheduled_jobs_job_kind_check;
alter table amc.scheduled_jobs
    add constraint scheduled_jobs_job_kind_check check (job_kind in ('PUBLISH','REFRESH','LIFECYCLE','WITHDRAW'));

alter table amc.publication_attempts drop constraint if exists publication_attempts_state_check;
alter table amc.publication_attempts
    add constraint publication_attempts_state_check check (state in (
        'SPEC','VALIDATED','AUTHORIZED','APPROVED','EXECUTING','READBACK','RECONCILED','VERIFIED','BLOCKED','FAILED','UNCERTAIN',
        'WITHDRAWING','WITHDRAWN','WITHDRAWAL_UNCERTAIN'));

alter table amc.publication_receipts drop constraint if exists publication_receipts_kind_check;
alter table amc.publication_receipts
    add constraint publication_receipts_kind_check check (kind in ('dispatch_permit','execution','observation','withdrawal'));
