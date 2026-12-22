-- UP
CREATE TABLE project_plans (
    plan_id SERIAL PRIMARY KEY,
    proj_id INTEGER UNIQUE NOT NULL REFERENCES project(proj_id) ON DELETE RESTRICT,
    description TEXT,
    priority VARCHAR(20) NOT NULL DEFAULT 'Medium'
        CHECK (priority IN ('Low', 'Medium', 'High', 'Critical')),
    status VARCHAR(20) NOT NULL DEFAULT 'Not Started'
        CHECK (status IN ('Not Started', 'Active', 'On Hold', 'Completed', 'Cancelled')),
    bac NUMERIC(14,2) NULL CHECK (bac IS NULL OR bac > 0),
    manager_id INTEGER NULL REFERENCES employees(id) ON DELETE SET NULL,
    head_id INTEGER NULL REFERENCES employees(id) ON DELETE SET NULL,
    planned_start_date DATE,
    original_end_date DATE,
    current_end_date DATE,
    required_headcount INTEGER NULL CHECK (required_headcount IS NULL OR required_headcount > 0),
    cost_tracking_started BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (planned_start_date IS NULL OR original_end_date IS NULL OR original_end_date >= planned_start_date),
    CHECK (planned_start_date IS NULL OR current_end_date IS NULL OR current_end_date >= planned_start_date)
);

CREATE TABLE project_expenses (
    expense_id SERIAL PRIMARY KEY,
    proj_id INTEGER NOT NULL REFERENCES project(proj_id) ON DELETE RESTRICT,
    amount NUMERIC(14,2) NOT NULL CHECK (amount > 0),
    expense_date DATE NOT NULL,
    category VARCHAR(40) NOT NULL CHECK (
        category IN (
            'Cloud & Infrastructure',
            'Software & Licenses',
            'Hardware',
            'External Services',
            'Travel & Operations',
            'Other'
        )
    ),
    vendor VARCHAR(120),
    reference_no VARCHAR(80),
    description TEXT NOT NULL,
    notes TEXT,
    created_by INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    updated_by INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    deleted_at TIMESTAMPTZ NULL,
    deleted_by INTEGER NULL REFERENCES users(id) ON DELETE RESTRICT
);

CREATE TABLE project_milestones (
    milestone_id SERIAL PRIMARY KEY,
    proj_id INTEGER NOT NULL REFERENCES project(proj_id) ON DELETE RESTRICT,
    title VARCHAR(120) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'Not Started'
        CHECK (status IN ('Not Started', 'In Progress', 'Completed', 'Blocked')),
    weight NUMERIC(8,2) NOT NULL CHECK (weight > 0),
    planned_start DATE NOT NULL,
    planned_end DATE NOT NULL CHECK (planned_end >= planned_start),
    completion_pct NUMERIC(5,2) NOT NULL DEFAULT 0 CHECK (completion_pct BETWEEN 0 AND 100),
    actual_completion_date DATE NULL,
    CHECK (
        (status = 'Completed' AND completion_pct = 100 AND actual_completion_date IS NOT NULL)
        OR (status <> 'Completed' AND completion_pct < 100)
    )
);

CREATE TABLE project_assignments (
    id SERIAL PRIMARY KEY,
    proj_id INTEGER NOT NULL REFERENCES project(proj_id) ON DELETE RESTRICT,
    employee_id INTEGER NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    role VARCHAR(60) NOT NULL,
    allocation_pct INTEGER NOT NULL CHECK (allocation_pct BETWEEN 1 AND 100),
    UNIQUE (proj_id, employee_id)
);

CREATE TABLE project_deadline_changes (
    change_id SERIAL PRIMARY KEY,
    proj_id INTEGER NOT NULL REFERENCES project(proj_id) ON DELETE RESTRICT,
    old_end_date DATE NOT NULL,
    new_end_date DATE NOT NULL,
    reason TEXT NOT NULL,
    requested_by INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    approved_by INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    changed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE project_risks (
    risk_id SERIAL PRIMARY KEY,
    proj_id INTEGER NOT NULL REFERENCES project(proj_id) ON DELETE RESTRICT,
    title VARCHAR(120) NOT NULL,
    severity VARCHAR(20) NOT NULL CHECK (severity IN ('Low', 'Medium', 'High', 'Critical')),
    likelihood VARCHAR(20) NOT NULL CHECK (likelihood IN ('Low', 'Medium', 'High')),
    status VARCHAR(20) NOT NULL DEFAULT 'Open'
        CHECK (status IN ('Open', 'Mitigated', 'Accepted', 'Closed')),
    mitigation TEXT,
    owner_id INTEGER NULL REFERENCES employees(id) ON DELETE SET NULL
);

CREATE INDEX idx_project_expenses_proj_date ON project_expenses(proj_id, expense_date);
CREATE INDEX idx_project_milestones_proj_status ON project_milestones(proj_id, status);
CREATE INDEX idx_project_assignments_emp ON project_assignments(employee_id);
CREATE INDEX idx_project_deadline_changes_proj ON project_deadline_changes(proj_id);
CREATE INDEX idx_project_risks_proj_status ON project_risks(proj_id, status);

-- DOWN
DROP TABLE IF EXISTS project_risks;
DROP TABLE IF EXISTS project_deadline_changes;
DROP TABLE IF EXISTS project_assignments;
DROP TABLE IF EXISTS project_milestones;
DROP TABLE IF EXISTS project_expenses;
DROP TABLE IF EXISTS project_plans;
