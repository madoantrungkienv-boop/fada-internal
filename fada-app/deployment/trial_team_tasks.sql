CREATE SCHEMA IF NOT EXISTS fada_task_trial;
REVOKE ALL ON SCHEMA fada_task_trial FROM PUBLIC;

CREATE TABLE IF NOT EXISTS fada_task_trial.source_rows (
    relation text NOT NULL,
    position integer NOT NULL,
    payload jsonb NOT NULL,
    PRIMARY KEY (relation, position)
);

CREATE TEMP VIEW projects_to_import AS
SELECT (row_data->>'team')::uuid AS id, row_data->'payload' AS portal
FROM incoming WHERE row_data->>'relation' = 'projects';

CREATE TEMP VIEW tasks_to_import AS
SELECT (row_data->>'task')::uuid AS id,
       (row_data->>'team')::uuid AS team_id,
       row_data->'payload' AS portal,
       row_data->>'user' AS assignee,
       row_data->>'native_status' AS status
FROM incoming WHERE row_data->>'relation' = 'jobs';

DO $$ DECLARE
    company uuid := current_setting('fada.trial_tenant')::uuid;
BEGIN
    IF NOT EXISTS (SELECT FROM tenants WHERE id = company AND slug = 'fada' AND status = 'active')
       OR NOT EXISTS (SELECT FROM agents WHERE tenant_id = company AND agent_key = 'fada-manager') THEN
        RAISE EXCEPTION 'The restored Gateway must have the Fada tenant and manager agent';
    END IF;
    IF EXISTS (
        SELECT FROM tasks_to_import t LEFT JOIN projects_to_import p ON p.id = t.team_id WHERE p.id IS NULL
    ) THEN
        RAISE EXCEPTION 'A Portal task references a missing project';
    END IF;
    IF EXISTS (
        SELECT relation, position, payload FROM fada_task_trial.source_rows
        EXCEPT
        SELECT row_data->>'relation', (row_data->>'position')::integer, row_data->'payload' FROM incoming
    ) OR (
        EXISTS (SELECT FROM fada_task_trial.source_rows)
        AND (SELECT count(*) FROM fada_task_trial.source_rows) != (SELECT count(*) FROM incoming)
    ) THEN
        RAISE EXCEPTION 'This trial already contains a different snapshot. Restore a fresh clone';
    END IF;
END $$;

INSERT INTO fada_task_trial.source_rows (relation, position, payload)
SELECT row_data->>'relation', (row_data->>'position')::integer, row_data->'payload'
FROM incoming ON CONFLICT DO NOTHING;

INSERT INTO agent_teams (id, tenant_id, name, lead_agent_id, created_by, settings)
SELECT p.id, a.tenant_id, p.portal->>'name', a.id, 'fada-task-trial',
       jsonb_build_object('fada_portal_project_id', p.portal->'id')
FROM projects_to_import p CROSS JOIN agents a
WHERE a.tenant_id = current_setting('fada.trial_tenant')::uuid AND a.agent_key = 'fada-manager'
ON CONFLICT (id) DO NOTHING;

INSERT INTO team_tasks (id, tenant_id, team_id, subject, description, status, assignee_user_id,
                        user_id, task_type, priority, metadata)
SELECT t.id, current_setting('fada.trial_tenant')::uuid, t.team_id, t.portal->>'title',
       '/job/' || (t.portal->>'id'), t.status, t.assignee, t.assignee, 'fada-human',
       CASE t.portal->>'priority' WHEN 'Cao' THEN 1 ELSE 0 END,
       jsonb_build_object('fada_portal_id', t.portal->'id', 'fada_status', t.portal->'status',
                          'fada_due', t.portal->'due', 'fada_revision', t.portal->'revision',
                          'fada_assignment_version', t.portal->'assignment_version',
                          'fada_schedule_version', t.portal->'schedule_version')
FROM tasks_to_import t ON CONFLICT (id) DO NOTHING;

DO $$ BEGIN
    IF EXISTS (
        SELECT FROM projects_to_import p LEFT JOIN agent_teams a ON a.id = p.id
        WHERE a.id IS NULL OR a.tenant_id != current_setting('fada.trial_tenant')::uuid
        OR a.created_by != 'fada-task-trial' OR a.name IS DISTINCT FROM p.portal->>'name'
        OR a.settings->'fada_portal_project_id' IS DISTINCT FROM p.portal->'id'
    ) OR EXISTS (
        SELECT FROM tasks_to_import expected LEFT JOIN team_tasks actual ON actual.id = expected.id
        WHERE actual.id IS NULL OR actual.tenant_id != current_setting('fada.trial_tenant')::uuid
        OR actual.task_type != 'fada-human' OR actual.team_id != expected.team_id
        OR actual.status != expected.status OR actual.assignee_user_id IS DISTINCT FROM expected.assignee
        OR actual.user_id IS DISTINCT FROM expected.assignee OR actual.priority IS DISTINCT FROM
            CASE expected.portal->>'priority' WHEN 'Cao' THEN 1 ELSE 0 END
        OR actual.subject IS DISTINCT FROM expected.portal->>'title'
        OR actual.description IS DISTINCT FROM '/job/' || (expected.portal->>'id')
        OR actual.metadata->'fada_portal_id' IS DISTINCT FROM expected.portal->'id'
        OR actual.metadata->'fada_status' IS DISTINCT FROM expected.portal->'status'
        OR actual.metadata->'fada_due' IS DISTINCT FROM expected.portal->'due'
        OR actual.metadata->'fada_revision' IS DISTINCT FROM expected.portal->'revision'
        OR actual.metadata->'fada_assignment_version' IS DISTINCT FROM expected.portal->'assignment_version'
        OR actual.metadata->'fada_schedule_version' IS DISTINCT FROM expected.portal->'schedule_version'
    ) THEN
        RAISE EXCEPTION 'Native task or team mapping did not match the Portal snapshot';
    END IF;
END $$;
