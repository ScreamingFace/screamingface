-- C14 generalized PostgreSQL 16 qualification candidate writers, v2 (test-only).
-- Load immediately after x5_c14_schema.sql. Transaction-neutral: the caller
-- owns commit/rollback. No external broker calls or stop dispatch happen here.

-- 1. First-terminal arbitration for standalone prepared GET admissions.
-- Guarded UPDATE sets (terminal_kind, terminal_at) once; if that winner is 'stopped',
-- the same transaction atomically inserts one pending GET-only stop_obligations row.
CREATE FUNCTION c14_g4_candidate_v2.record_get_terminal(
    p_admission_id uuid,
    p_terminal_kind text,
    p_terminal_at timestamptz
) RETURNS boolean
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
AS $record_get_terminal$
BEGIN
    IF p_admission_id IS NULL
       OR p_terminal_at IS NULL
       OR p_terminal_kind IS NULL
       OR p_terminal_kind NOT IN ('succeeded', 'failed', 'stopped')
    THEN
        RAISE EXCEPTION 'Expected an admission ID, a supported terminal kind, and a terminal timestamp'
            USING ERRCODE = '22023';
    END IF;

    UPDATE c14_g4_candidate_v2.admission_decisions AS decision
    SET terminal_kind = p_terminal_kind,
        terminal_at = p_terminal_at
    WHERE decision.admission_id = p_admission_id
      AND decision.admission_kind = 'get'
      AND decision.terminal_kind IS NULL
      AND decision.terminal_at IS NULL;

    IF NOT FOUND THEN
        RETURN false;
    END IF;

    IF p_terminal_kind = 'stopped' THEN
        INSERT INTO c14_g4_candidate_v2.stop_obligations (
            admission_id, admission_kind, terminal_kind, terminal_at
        )
        VALUES (p_admission_id, 'get', p_terminal_kind, p_terminal_at);
    END IF;

    RETURN true;
END;
$record_get_terminal$;

-- 2. Single-shot atomic completion of a pending GET stop obligation.
-- The Engine stop owner calls this ONLY after stop_bound succeeded AND stop_landed
-- observed a real TerminatedEvent at the events tail (never on control-accept or ACK).
CREATE FUNCTION c14_g4_candidate_v2.complete_stop_obligation(
    p_admission_id uuid,
    p_completed_at timestamptz
) RETURNS boolean
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
AS $complete_stop_obligation$
BEGIN
    IF p_admission_id IS NULL OR p_completed_at IS NULL THEN
        RAISE EXCEPTION 'Expected an admission ID and a completion timestamp'
            USING ERRCODE = '22023';
    END IF;

    UPDATE c14_g4_candidate_v2.stop_obligations AS obligation
    SET completed_at = p_completed_at
    WHERE obligation.admission_id = p_admission_id
      AND obligation.completed_at IS NULL;

    RETURN FOUND;
END;
$complete_stop_obligation$;
