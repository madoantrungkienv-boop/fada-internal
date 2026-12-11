CREATE TABLE fada_work_items (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    subject VARCHAR(240) NOT NULL CHECK (btrim(subject) <> ''),
    brief TEXT NOT NULL CHECK (btrim(brief) <> ''),
    assignee VARCHAR(255) NOT NULL,
    created_by VARCHAR(255) NOT NULL,
    due_at TIMESTAMPTZ NOT NULL,
    status TEXT NOT NULL DEFAULT 'assigned'
        CHECK (status IN ('assigned', 'in_progress', 'submitted', 'changes_requested', 'approved')),
    revision INT NOT NULL DEFAULT 1 CHECK (revision > 0),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX fada_work_assignee
    ON fada_work_items (tenant_id, assignee, due_at);
CREATE INDEX fada_work_review
    ON fada_work_items (tenant_id, status, due_at);

CREATE TABLE fada_work_events (
    item_id UUID NOT NULL REFERENCES fada_work_items(id) ON DELETE CASCADE,
    revision INT NOT NULL CHECK (revision > 0),
    action TEXT NOT NULL CHECK (action IN ('assign', 'accept', 'submit', 'request_changes', 'approve')),
    actor VARCHAR(255) NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (item_id, revision)
);
