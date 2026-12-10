-- PR 03: additive S06 storage. Apply on fresh or existing Lesson 11 SQL.
-- Commit raw acceptance separately from processed writes (PR 05).
CREATE TABLE IF NOT EXISTS s06_raw_events (
    run_id TEXT NOT NULL CHECK (run_id ~ '^[A-Za-z0-9-]{1,64}$'),
    event_id TEXT NOT NULL CHECK (length(btrim(event_id)) > 0),
    device_id TEXT NOT NULL CHECK (length(btrim(device_id)) > 0),
    observed_at TIMESTAMPTZ NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    payload JSONB NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
    PRIMARY KEY (run_id, event_id),
    UNIQUE (run_id, event_id, device_id, observed_at),
    CHECK (payload ?& ARRAY['run_id', 'event_id', 'device_id', 'timestamp']),
    CHECK (jsonb_typeof(payload->'run_id') = 'string'
       AND jsonb_typeof(payload->'event_id') = 'string'
       AND jsonb_typeof(payload->'device_id') = 'string'
       AND jsonb_typeof(payload->'timestamp') = 'string'),
    CHECK (payload->>'run_id' = run_id AND payload->>'event_id' = event_id
       AND payload->>'device_id' = device_id),
    CHECK ((payload->>'timestamp')::timestamptz = observed_at)
);

CREATE INDEX IF NOT EXISTS ix_s06_raw_device_time
    ON s06_raw_events (run_id, device_id, observed_at DESC, event_id);

CREATE TABLE IF NOT EXISTS s06_processed_readings (
    run_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    device_id TEXT NOT NULL,
    observed_at TIMESTAMPTZ NOT NULL,
    processed_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    sensor_field TEXT NOT NULL,
    numeric_value NUMERIC,
    boolean_value BOOLEAN,
    unit TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status = 'accepted'),
    supplier TEXT,
    source_id TEXT,
    source_status TEXT,
    PRIMARY KEY (run_id, event_id),
    FOREIGN KEY (run_id, event_id, device_id, observed_at)
        REFERENCES s06_raw_events (run_id, event_id, device_id, observed_at),
    CHECK (
        (sensor_field = 'room_temperature' AND unit = 'deg C'
         AND numeric_value IS NOT NULL AND boolean_value IS NULL)
        OR (sensor_field = 'room_humidity' AND unit = '%RH'
         AND numeric_value IS NOT NULL AND boolean_value IS NULL)
        OR (sensor_field = 'electricity_consumption' AND unit = 'W'
         AND numeric_value IS NOT NULL AND boolean_value IS NULL)
        OR (sensor_field = 'motion_status' AND unit = 'boolean'
         AND numeric_value IS NULL AND boolean_value IS NOT NULL)
    ),
    CHECK (numeric_value IS NULL OR
        numeric_value NOT IN ('NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric))
);

CREATE INDEX IF NOT EXISTS ix_s06_processed_device_field_time
    ON s06_processed_readings
       (run_id, device_id, sensor_field, observed_at DESC, event_id);
