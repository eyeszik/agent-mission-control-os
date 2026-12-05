-- ASI10 shared session halt + ASI03 capability-token (JTI) replay protection, shared across every
-- worker and process on this database. Replaces the former runtime-created ("lazy DDL") tables that
-- swallowed their own errors; the council gateway now consults these on every tool call.
--
-- Like amc.hmac_replay_nonces (migration 20261104), these are global security infrastructure written
-- only by the backend (owning) role: they carry no tenant_id, so RLS is ENABLED (not forced) with no
-- policy — any non-owner Data API role is denied every row. A tenant-scoped policy would be wrong here:
-- a JTI must be unique across the whole system, and a global/tenant halt must be visible regardless of
-- the current transaction's tenant context. Mirrors SQLite migration v24.
--
-- Additive only.
-- Rollback (nothing else references these):
--   DROP TABLE IF EXISTS amc.asi10_halts;
--   DROP TABLE IF EXISTS amc.capability_jtis;

CREATE TABLE IF NOT EXISTS amc.asi10_halts (
    halt_id text PRIMARY KEY,
    scope text NOT NULL,
    scope_key text NOT NULL,
    reason text NOT NULL,
    issuer text NOT NULL,
    created_at text NOT NULL,
    expires_at text,
    UNIQUE (scope, scope_key)
);
CREATE INDEX IF NOT EXISTS idx_amc_asi10_halts_scope ON amc.asi10_halts(scope, scope_key);
ALTER TABLE amc.asi10_halts ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON amc.asi10_halts FROM anon, authenticated;

CREATE TABLE IF NOT EXISTS amc.capability_jtis (
    jti text PRIMARY KEY CHECK (char_length(jti) BETWEEN 1 AND 128),
    issuer text NOT NULL,
    expires_at bigint NOT NULL,
    recorded_at bigint NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_amc_capability_jtis_expiry ON amc.capability_jtis(expires_at);
ALTER TABLE amc.capability_jtis ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON amc.capability_jtis FROM anon, authenticated;
