-- PR 08: command records supplied by the controller and actual device reports.
-- No FK to commands: reports may arrive first, and correlate when records arrive.
CREATE TABLE IF NOT EXISTS s06_commands (
    run_id TEXT NOT NULL CHECK (run_id ~ '^[A-Za-z0-9-]{1,64}$'),
    device_id TEXT NOT NULL,
    command_event_id TEXT NOT NULL,
    command TEXT NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL,
    payload JSONB NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(metadata) = 'object'),
    PRIMARY KEY (run_id, device_id, command_event_id),
    CHECK (payload ?& ARRAY['event_id', 'run_id', 'device_id', 'command']),
    CHECK (payload->>'event_id' = command_event_id
       AND payload->>'run_id' = run_id AND payload->>'device_id' = device_id
       AND payload->>'command' = command)
);

CREATE TABLE IF NOT EXISTS s06_state_reports (
    run_id TEXT NOT NULL CHECK (run_id ~ '^[A-Za-z0-9-]{1,64}$'),
    device_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    payload_hash TEXT NOT NULL CHECK (payload_hash ~ '^[0-9a-f]{64}$'),
    command_event_id TEXT NOT NULL,
    command TEXT,
    status TEXT NOT NULL CHECK (status IN ('applied', 'rejected')),
    reported_at TIMESTAMPTZ NOT NULL,
    received_at TIMESTAMPTZ NOT NULL,
    payload JSONB NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
    PRIMARY KEY (run_id, device_id, event_id, payload_hash),
    CHECK (payload ?& ARRAY['event_id', 'run_id', 'device_id', 'command_event_id', 'status']),
    CHECK (event_id = command_event_id || '-state-' || device_id),
    CHECK (payload->>'event_id' = event_id AND payload->>'run_id' = run_id
       AND payload->>'device_id' = device_id
       AND payload->>'command_event_id' = command_event_id
       AND payload->>'status' = status)
);

CREATE INDEX IF NOT EXISTS ix_s06_command_history
    ON s06_commands (run_id, device_id, recorded_at DESC, command_event_id);
CREATE INDEX IF NOT EXISTS ix_s06_report_correlation
    ON s06_state_reports (run_id, device_id, command_event_id, reported_at DESC);
CREATE INDEX IF NOT EXISTS ix_s06_report_device_time
    ON s06_state_reports (run_id, device_id, reported_at DESC, received_at DESC);
