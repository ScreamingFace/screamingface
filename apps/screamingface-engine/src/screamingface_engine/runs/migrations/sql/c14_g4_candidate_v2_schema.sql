-- C14 generalized PostgreSQL 16 qualification candidate schema, v2 (test-only).
-- Transaction-neutral: caller owns the SERIALIZABLE transaction and runs real
-- public.runs migrations 0001-0003 first. Makes no changes to public or roles.
CREATE SCHEMA c14_g4_candidate_v2;

-- 1. Generation & quota storage (global/principal/generation identity domain).
CREATE TABLE c14_g4_candidate_v2.principal_guards (
    id BIGSERIAL PRIMARY KEY,
    principal_key TEXT NOT NULL CHECK (principal_key <> ''),
    CONSTRAINT c14_principal_guard_uq UNIQUE (principal_key)
);

CREATE TABLE c14_g4_candidate_v2.logical_keys (
    id BIGSERIAL PRIMARY KEY,
    principal_key TEXT NOT NULL CHECK (principal_key <> ''),
    kind TEXT NOT NULL CHECK (kind IN ('definition', 'question')),
    digest TEXT NOT NULL CHECK (digest ~ '^sha256:[0-9a-f]{64}$'),
    current_generation_id UUID,
    staged_generation_id UUID,
    next_generation BIGINT NOT NULL DEFAULT 1 CHECK (next_generation > 0),
    CONSTRAINT c14_logical_key_uq UNIQUE (principal_key, kind, digest)
);

CREATE TABLE c14_g4_candidate_v2.quota_shards (
    scope TEXT NOT NULL CHECK (scope IN ('global', 'principal')),
    subject TEXT NOT NULL CHECK (subject <> ''),
    shard SMALLINT NOT NULL CHECK (shard BETWEEN 0 AND 15),
    cap_objects BIGINT NOT NULL CHECK (cap_objects > 0),
    cap_bytes BIGINT NOT NULL CHECK (cap_bytes > 0),
    staged_objects BIGINT NOT NULL DEFAULT 0 CHECK (staged_objects >= 0),
    staged_bytes BIGINT NOT NULL DEFAULT 0 CHECK (staged_bytes >= 0),
    committed_objects BIGINT NOT NULL DEFAULT 0 CHECK (committed_objects >= 0),
    committed_bytes BIGINT NOT NULL DEFAULT 0 CHECK (committed_bytes >= 0),
    held_objects BIGINT NOT NULL DEFAULT 0 CHECK (held_objects >= 0),
    held_bytes BIGINT NOT NULL DEFAULT 0 CHECK (held_bytes >= 0),
    expired_objects BIGINT NOT NULL DEFAULT 0 CHECK (expired_objects >= 0),
    expired_bytes BIGINT NOT NULL DEFAULT 0 CHECK (expired_bytes >= 0),
    CONSTRAINT c14_quota_shard_uq UNIQUE (scope, subject, shard)
);

CREATE TABLE c14_g4_candidate_v2.generations (
    id UUID PRIMARY KEY,
    logical_key_id BIGINT NOT NULL REFERENCES c14_g4_candidate_v2.logical_keys(id) ON DELETE RESTRICT,
    generation_no BIGINT NOT NULL CHECK (generation_no > 0),
    principal_key TEXT NOT NULL CHECK (principal_key <> ''),
    kind TEXT NOT NULL CHECK (kind IN ('definition', 'question')),
    digest TEXT NOT NULL CHECK (digest ~ '^sha256:[0-9a-f]{64}$'),
    codec TEXT NOT NULL DEFAULT 'identity' CHECK (codec <> ''),
    size_bytes BIGINT NOT NULL CHECK (size_bytes >= 0),
    payload BYTEA,
    state TEXT NOT NULL CHECK (state IN ('staged', 'committed', 'expired', 'tombstoned')),
    staged_at TIMESTAMPTZ NOT NULL,
    base_expiry TIMESTAMPTZ NOT NULL,
    hold_cutoff TIMESTAMPTZ,
    revoked_at TIMESTAMPTZ,
    active_holds BIGINT NOT NULL DEFAULT 0 CHECK (active_holds >= 0),
    quota_shard SMALLINT NOT NULL CHECK (quota_shard BETWEEN 0 AND 15),
    CONSTRAINT c14_generation_uq UNIQUE (logical_key_id, generation_no),
    CONSTRAINT c14_generation_owner_kind UNIQUE (id, principal_key, kind)
);

ALTER TABLE c14_g4_candidate_v2.logical_keys
    ADD CONSTRAINT c14_current_generation_fk FOREIGN KEY (current_generation_id)
    REFERENCES c14_g4_candidate_v2.generations(id) ON DELETE RESTRICT;

ALTER TABLE c14_g4_candidate_v2.logical_keys
    ADD CONSTRAINT c14_staged_generation_fk FOREIGN KEY (staged_generation_id)
    REFERENCES c14_g4_candidate_v2.generations(id) ON DELETE RESTRICT;

CREATE FUNCTION c14_g4_candidate_v2.guard_generation_identity()
RETURNS trigger
LANGUAGE plpgsql
AS $guard_generation_identity$
BEGIN
    IF OLD.id <> NEW.id OR OLD.logical_key_id <> NEW.logical_key_id
       OR OLD.generation_no <> NEW.generation_no
       OR OLD.principal_key <> NEW.principal_key
       OR OLD.kind <> NEW.kind
       OR OLD.digest <> NEW.digest
       OR OLD.codec <> NEW.codec
       OR OLD.size_bytes <> NEW.size_bytes
       OR (OLD.state <> 'staged' AND NEW.payload IS DISTINCT FROM OLD.payload
           AND NOT (NEW.state = 'tombstoned' AND NEW.payload IS NULL))
       OR (OLD.state = 'committed' AND NEW.state NOT IN ('committed', 'expired'))
       OR (OLD.state = 'expired' AND NEW.state NOT IN ('expired', 'tombstoned'))
       OR (OLD.state = 'tombstoned' AND NEW.state <> 'tombstoned') THEN
        RAISE EXCEPTION 'immutable generation identity or committed payload';
    END IF;
    RETURN NEW;
END;
$guard_generation_identity$;

CREATE TRIGGER c14_generation_immutable
BEFORE UPDATE ON c14_g4_candidate_v2.generations
FOR EACH ROW EXECUTE FUNCTION c14_g4_candidate_v2.guard_generation_identity();

-- 2. Generalized admission decisions & early stop markers.
-- Registered Runs keep their public.runs(id) FK and never collapse Candidate
-- terminals into admission_decisions.terminal_kind. Standalone GETs carry
-- run_id IS NULL, canonical topic, duplicate_until, and immutable first-terminal.
CREATE TABLE c14_g4_candidate_v2.admission_decisions (
    decision_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    topic TEXT UNIQUE CHECK (topic <> ''),
    admission_id UUID UNIQUE,
    admission_kind TEXT CHECK (admission_kind IN ('run', 'get')),
    run_id VARCHAR(36) UNIQUE REFERENCES public.runs(id) ON DELETE RESTRICT,
    principal_key TEXT CHECK (principal_key <> ''),
    intent_fingerprint TEXT CHECK (intent_fingerprint <> ''),
    t0 TIMESTAMPTZ,
    t_read TIMESTAMPTZ,
    t_cleanup TIMESTAMPTZ,
    horizon_version INTEGER CHECK (horizon_version > 0),
    duplicate_until TIMESTAMPTZ,
    marker_token_expires_at TIMESTAMPTZ,
    marker_keep_until TIMESTAMPTZ,
    terminal_kind TEXT CHECK (terminal_kind IN ('succeeded', 'failed', 'stopped')),
    terminal_at TIMESTAMPTZ,
    CONSTRAINT admission_kind_identity UNIQUE (admission_id, admission_kind),
    CONSTRAINT admission_hold_identity UNIQUE (admission_id, principal_key, t_cleanup),
    CONSTRAINT admission_terminal_identity UNIQUE (
        admission_id, admission_kind, terminal_kind, terminal_at
    ),
    CONSTRAINT admission_or_marker CHECK (
        (
            admission_id IS NULL
            AND admission_kind IS NULL
            AND topic IS NOT NULL
            AND run_id IS NULL
            AND principal_key IS NULL
            AND intent_fingerprint IS NULL
            AND t0 IS NULL AND t_read IS NULL AND t_cleanup IS NULL
            AND horizon_version IS NULL
            AND duplicate_until IS NULL
            AND marker_token_expires_at IS NOT NULL
            AND marker_keep_until IS NOT NULL
            AND marker_keep_until >= marker_token_expires_at
            AND terminal_kind IS NULL AND terminal_at IS NULL
        ) OR (
            admission_id IS NOT NULL
            AND admission_kind IS NOT NULL
            AND principal_key IS NOT NULL
            AND intent_fingerprint IS NOT NULL
            AND t0 IS NOT NULL AND t_read IS NOT NULL AND t_cleanup IS NOT NULL
            AND t0 <= t_read AND t_read <= t_cleanup
            AND horizon_version IS NOT NULL
            AND marker_token_expires_at IS NULL AND marker_keep_until IS NULL
            AND (
                (admission_kind = 'run' AND run_id IS NOT NULL AND topic IS NULL
                    AND duplicate_until IS NULL
                    AND terminal_kind IS NULL AND terminal_at IS NULL)
                OR
                (admission_kind = 'get' AND run_id IS NULL AND topic IS NOT NULL
                    AND duplicate_until IS NOT NULL AND duplicate_until >= t0)
            )
        )
    ),
    CONSTRAINT terminal_is_paired CHECK (
        (terminal_kind IS NULL AND terminal_at IS NULL)
        OR (
            admission_kind = 'get'
            AND terminal_kind IS NOT NULL
            AND terminal_at IS NOT NULL
            AND terminal_at >= t0
        )
    )
);

CREATE FUNCTION c14_g4_candidate_v2.guard_admission_terminal_immutable()
RETURNS trigger
LANGUAGE plpgsql
AS $guard_admission_terminal_immutable$
BEGIN
    IF OLD.decision_id IS DISTINCT FROM NEW.decision_id
       OR OLD.topic IS DISTINCT FROM NEW.topic
       OR OLD.admission_id IS DISTINCT FROM NEW.admission_id
       OR OLD.admission_kind IS DISTINCT FROM NEW.admission_kind
       OR OLD.run_id IS DISTINCT FROM NEW.run_id
       OR OLD.principal_key IS DISTINCT FROM NEW.principal_key
       OR OLD.intent_fingerprint IS DISTINCT FROM NEW.intent_fingerprint
       OR OLD.t0 IS DISTINCT FROM NEW.t0
       OR OLD.t_read IS DISTINCT FROM NEW.t_read
       OR OLD.t_cleanup IS DISTINCT FROM NEW.t_cleanup
       OR OLD.horizon_version IS DISTINCT FROM NEW.horizon_version
       OR OLD.duplicate_until IS DISTINCT FROM NEW.duplicate_until
       OR OLD.marker_token_expires_at IS DISTINCT FROM NEW.marker_token_expires_at
       OR OLD.marker_keep_until IS DISTINCT FROM NEW.marker_keep_until THEN
        RAISE EXCEPTION 'immutable admission or marker identity'
            USING ERRCODE = '23514';
    END IF;
    IF OLD.admission_kind IS DISTINCT FROM 'get'
       AND (NEW.terminal_kind IS NOT NULL OR NEW.terminal_at IS NOT NULL) THEN
        RAISE EXCEPTION 'only GET admissions carry an admission-level terminal'
            USING ERRCODE = '23514';
    END IF;
    IF (OLD.terminal_kind IS NOT NULL OR OLD.terminal_at IS NOT NULL)
       AND (NEW.terminal_kind IS DISTINCT FROM OLD.terminal_kind
            OR NEW.terminal_at IS DISTINCT FROM OLD.terminal_at) THEN
        RAISE EXCEPTION 'established GET terminal is immutable'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$guard_admission_terminal_immutable$;

CREATE TRIGGER c14_admission_immutable
BEFORE UPDATE ON c14_g4_candidate_v2.admission_decisions
FOR EACH ROW EXECUTE FUNCTION c14_g4_candidate_v2.guard_admission_terminal_immutable();

-- 3. Execution slots: single internal GET slot index 0; Run preserves Candidate indices.
CREATE TABLE c14_g4_candidate_v2.admission_slots (
    admission_id UUID NOT NULL,
    admission_kind TEXT NOT NULL CHECK (admission_kind IN ('run', 'get')),
    slot_index INTEGER NOT NULL CHECK (slot_index >= 0),
    PRIMARY KEY (admission_id, slot_index),
    CONSTRAINT slot_requires_admission
        FOREIGN KEY (admission_id, admission_kind)
        REFERENCES c14_g4_candidate_v2.admission_decisions (admission_id, admission_kind)
        ON DELETE RESTRICT,
    CONSTRAINT get_single_slot_zero
        CHECK (admission_kind <> 'get' OR slot_index = 0)
);

-- 4. Generalized input holds & slot-scoped input bindings.
CREATE TABLE c14_g4_candidate_v2.input_holds (
    admission_id UUID NOT NULL,
    generation_id UUID NOT NULL,
    principal_key TEXT NOT NULL,
    input_kind TEXT NOT NULL,
    hold_until TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (admission_id, generation_id),
    CONSTRAINT hold_identity_kind UNIQUE (admission_id, generation_id, input_kind),
    CONSTRAINT hold_matches_admission
        FOREIGN KEY (admission_id, principal_key, hold_until)
        REFERENCES c14_g4_candidate_v2.admission_decisions
            (admission_id, principal_key, t_cleanup)
        ON DELETE RESTRICT,
    CONSTRAINT hold_matches_generation
        FOREIGN KEY (generation_id, principal_key, input_kind)
        REFERENCES c14_g4_candidate_v2.generations (id, principal_key, kind)
        ON DELETE RESTRICT
);

CREATE TABLE c14_g4_candidate_v2.input_bindings (
    admission_id UUID NOT NULL,
    slot_index INTEGER NOT NULL CHECK (slot_index >= 0),
    router_binding TEXT NOT NULL CHECK (router_binding <> ''),
    input_kind TEXT NOT NULL,
    generation_id UUID NOT NULL,
    PRIMARY KEY (admission_id, slot_index, router_binding, input_kind),
    CONSTRAINT binding_requires_slot
        FOREIGN KEY (admission_id, slot_index)
        REFERENCES c14_g4_candidate_v2.admission_slots (admission_id, slot_index)
        ON DELETE RESTRICT,
    CONSTRAINT binding_requires_exact_hold
        FOREIGN KEY (admission_id, generation_id, input_kind)
        REFERENCES c14_g4_candidate_v2.input_holds (admission_id, generation_id, input_kind)
        ON DELETE RESTRICT
);

-- 5. GET-only durable stop obligations (ordinary Run stop_owed stays on run_candidates).
CREATE TABLE c14_g4_candidate_v2.stop_obligations (
    admission_id UUID PRIMARY KEY,
    admission_kind TEXT NOT NULL DEFAULT 'get' CHECK (admission_kind = 'get'),
    terminal_kind TEXT NOT NULL CHECK (terminal_kind = 'stopped'),
    terminal_at TIMESTAMPTZ NOT NULL,
    completed_at TIMESTAMPTZ CHECK (completed_at >= terminal_at),
    CONSTRAINT obligation_requires_stopped_get
        FOREIGN KEY (admission_id, admission_kind, terminal_kind, terminal_at)
        REFERENCES c14_g4_candidate_v2.admission_decisions
            (admission_id, admission_kind, terminal_kind, terminal_at)
        ON DELETE RESTRICT
);

CREATE INDEX stop_obligations_pending_idx
    ON c14_g4_candidate_v2.stop_obligations (terminal_at, admission_id)
    WHERE completed_at IS NULL;

CREATE FUNCTION c14_g4_candidate_v2.guard_stop_obligation_immutable()
RETURNS trigger
LANGUAGE plpgsql
AS $guard_stop_obligation_immutable$
BEGIN
    IF OLD.admission_id IS DISTINCT FROM NEW.admission_id
       OR OLD.admission_kind IS DISTINCT FROM NEW.admission_kind
       OR OLD.terminal_kind IS DISTINCT FROM NEW.terminal_kind
       OR OLD.terminal_at IS DISTINCT FROM NEW.terminal_at THEN
        RAISE EXCEPTION 'immutable stop obligation identity'
            USING ERRCODE = '23514';
    END IF;
    IF OLD.completed_at IS NOT NULL
       AND NEW.completed_at IS DISTINCT FROM OLD.completed_at THEN
        RAISE EXCEPTION 'completed stop obligation is immutable'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$guard_stop_obligation_immutable$;

CREATE TRIGGER c14_stop_obligation_immutable
BEFORE UPDATE ON c14_g4_candidate_v2.stop_obligations
FOR EACH ROW EXECUTE FUNCTION c14_g4_candidate_v2.guard_stop_obligation_immutable();

-- 6. Re-keyed authority state, claim fences, grants, decisions, events & global domains.
CREATE TABLE c14_g4_candidate_v2.authority_state (
    singleton BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (singleton),
    incarnation UUID NOT NULL,
    key_id TEXT NOT NULL CHECK (key_id <> ''),
    recovered_seq BIGINT NOT NULL DEFAULT 0 CHECK (recovered_seq >= 0),
    open BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE c14_g4_candidate_v2.claim_fences (
    id BIGSERIAL PRIMARY KEY,
    admission_id UUID NOT NULL,
    slot_index INTEGER NOT NULL CHECK (slot_index >= 0),
    current_epoch BIGINT NOT NULL DEFAULT 0 CHECK (current_epoch >= 0),
    epoch_high_water BIGINT NOT NULL DEFAULT 0 CHECK (epoch_high_water >= 0),
    op_seq BIGINT NOT NULL DEFAULT 0 CHECK (op_seq >= 0),
    incarnation UUID NOT NULL,
    key_id TEXT NOT NULL CHECK (key_id <> ''),
    current_claim_id UUID,
    current_worker TEXT,
    terminal_reason TEXT,
    terminal_at TIMESTAMPTZ,
    CONSTRAINT c14_claim_fence_uq UNIQUE (admission_id, slot_index),
    CONSTRAINT fence_requires_slot
        FOREIGN KEY (admission_id, slot_index)
        REFERENCES c14_g4_candidate_v2.admission_slots (admission_id, slot_index)
        ON DELETE RESTRICT
);

CREATE TABLE c14_g4_candidate_v2.claim_grants (
    id BIGSERIAL PRIMARY KEY,
    admission_id UUID NOT NULL,
    slot_index INTEGER NOT NULL CHECK (slot_index >= 0),
    claim_id UUID NOT NULL,
    worker TEXT NOT NULL CHECK (worker <> ''),
    capability_fingerprint TEXT NOT NULL CHECK (capability_fingerprint <> ''),
    granted_epoch BIGINT NOT NULL CHECK (granted_epoch > 0),
    incarnation UUID NOT NULL,
    key_id TEXT NOT NULL CHECK (key_id <> ''),
    cutoff TIMESTAMPTZ NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('minted', 'active', 'superseded', 'denied')),
    authority_event_id UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    journaled_at TIMESTAMPTZ,
    confirmed_at TIMESTAMPTZ,
    CONSTRAINT c14_claim_grant_uq UNIQUE (admission_id, slot_index, claim_id),
    CONSTRAINT grant_requires_fence
        FOREIGN KEY (admission_id, slot_index)
        REFERENCES c14_g4_candidate_v2.claim_fences (admission_id, slot_index)
        ON DELETE RESTRICT
);

CREATE TABLE c14_g4_candidate_v2.authority_decisions (
    id BIGSERIAL PRIMARY KEY,
    admission_id UUID NOT NULL,
    slot_index INTEGER NOT NULL CHECK (slot_index >= 0),
    op_seq BIGINT NOT NULL CHECK (op_seq > 0),
    operation TEXT NOT NULL CHECK (operation <> ''),
    claim_id UUID,
    epoch BIGINT,
    decision TEXT NOT NULL CHECK (decision <> ''),
    authority_at TIMESTAMPTZ NOT NULL,
    incarnation UUID NOT NULL,
    key_id TEXT NOT NULL CHECK (key_id <> ''),
    CONSTRAINT c14_authority_order_uq UNIQUE (admission_id, slot_index, op_seq),
    CONSTRAINT decision_requires_fence
        FOREIGN KEY (admission_id, slot_index)
        REFERENCES c14_g4_candidate_v2.claim_fences (admission_id, slot_index)
        ON DELETE RESTRICT
);

-- Admission-scoped events pair (admission_id, slot_index); global rotation/retirement,
-- revocation, and tombstone events keep both NULL in their existing global domain.
CREATE TABLE c14_g4_candidate_v2.authority_events (
    seq BIGSERIAL PRIMARY KEY,
    event_id UUID NOT NULL UNIQUE,
    admission_id UUID,
    slot_index INTEGER,
    kind TEXT NOT NULL CHECK (kind <> ''),
    payload JSONB NOT NULL,
    journaled_at TIMESTAMPTZ,
    CONSTRAINT event_slot_paired CHECK (
        (admission_id IS NULL AND slot_index IS NULL)
        OR (admission_id IS NOT NULL AND slot_index IS NOT NULL AND slot_index >= 0)
    ),
    CONSTRAINT event_requires_slot
        FOREIGN KEY (admission_id, slot_index)
        REFERENCES c14_g4_candidate_v2.admission_slots (admission_id, slot_index)
        ON DELETE RESTRICT
);

CREATE INDEX authority_events_admission_slot_idx
    ON c14_g4_candidate_v2.authority_events USING btree (admission_id, slot_index);

CREATE TABLE c14_g4_candidate_v2.journal_receipts (
    event_id UUID PRIMARY KEY,
    journal_seq BIGINT NOT NULL UNIQUE,
    fsynced_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE c14_g4_candidate_v2.tombstones (
    generation_id UUID PRIMARY KEY REFERENCES c14_g4_candidate_v2.generations(id) ON DELETE RESTRICT,
    event_id UUID NOT NULL UNIQUE,
    journaled_at TIMESTAMPTZ,
    confirmed_at TIMESTAMPTZ
);
