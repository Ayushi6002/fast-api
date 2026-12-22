-- UP
CREATE TABLE action_sync_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    last_refreshed_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE action_items (
    action_id SERIAL PRIMARY KEY,
    proj_id INTEGER NOT NULL REFERENCES project(proj_id) ON DELETE RESTRICT,
    alert_code VARCHAR(40) NOT NULL,
    severity VARCHAR(20) NOT NULL,
    reason TEXT NOT NULL,
    metric VARCHAR(80) NOT NULL,
    recommended_action TEXT NOT NULL,
    link_type VARCHAR(20) NOT NULL CHECK (link_type IN ('project', 'no_plan')),
    owner_id INTEGER NULL REFERENCES employees(id) ON DELETE RESTRICT,
    action_text TEXT NULL,
    due_date DATE NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'Open'
        CHECK (status IN ('Open', 'In Progress', 'Blocked', 'Resolved')),
    is_active_alert BOOLEAN NOT NULL DEFAULT TRUE,
    reopened_count INTEGER NOT NULL DEFAULT 0,
    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_seen_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    cleared_at TIMESTAMPTZ NULL,
    updated_by INTEGER NULL REFERENCES users(id) ON DELETE RESTRICT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (proj_id, alert_code)
);

CREATE TABLE action_item_history (
    history_id SERIAL PRIMARY KEY,
    action_id INTEGER NOT NULL REFERENCES action_items(action_id) ON DELETE RESTRICT,
    changed_by INTEGER NULL REFERENCES users(id) ON DELETE RESTRICT,
    event_type VARCHAR(30) NOT NULL
        CHECK (event_type IN ('created', 'updated', 'alert_no_longer_raised', 'alert_reopened')),
    old_values JSONB NULL,
    new_values JSONB NULL,
    changed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- DOWN
DROP TABLE IF EXISTS action_item_history;
DROP TABLE IF EXISTS action_items;
DROP TABLE IF EXISTS action_sync_state;
