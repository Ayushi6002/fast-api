-- UP
CREATE TABLE project_weekly_snapshots (
    snapshot_id SERIAL PRIMARY KEY,
    proj_id INTEGER NOT NULL REFERENCES project(proj_id) ON DELETE RESTRICT,
    week_start DATE NOT NULL,
    as_of_date DATE NOT NULL,
    health VARCHAR(30) NOT NULL,
    planned_progress_pct NUMERIC(5,2) NULL,
    actual_progress_pct NUMERIC(5,2) NULL,
    bac NUMERIC(14,2) NULL,
    actual_cost NUMERIC(14,2) NULL,
    spi NUMERIC(8,3) NULL,
    cpi NUMERIC(8,3) NULL,
    captured_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (proj_id, week_start)
);

-- DOWN
DROP TABLE IF EXISTS project_weekly_snapshots;
