CREATE TABLE fada_work.schema_state (
    version integer PRIMARY KEY CHECK (version = 1),
    tenant uuid NOT NULL REFERENCES public.tenants(id)
);

CREATE TABLE fada_work.project_teams (
    project_id bigint PRIMARY KEY REFERENCES fada_work.projects(id),
    team_id uuid NOT NULL UNIQUE REFERENCES public.agent_teams(id)
);

CREATE TABLE fada_work.task_content (
    task_id uuid PRIMARY KEY REFERENCES public.team_tasks(id) ON DELETE CASCADE,
    brief text NOT NULL,
    draft text NOT NULL,
    assignee text NOT NULL
);

CREATE VIEW fada_work.jobs AS
SELECT t.metadata->'fada_work'->>'id' AS id,
       t.subject::text AS title,
       private.brief,
       private.assignee,
       t.metadata->'fada_work'->>'due' AS due,
       t.metadata->'fada_work'->>'status' AS status,
       (t.metadata->'fada_work'->>'revision')::bigint AS revision,
       private.draft,
       (t.metadata->'fada_work'->>'project_id')::bigint AS project_id,
       t.metadata->'fada_work'->>'priority' AS priority,
       (t.metadata->'fada_work'->>'assignment_version')::bigint AS assignment_version,
       (t.metadata->'fada_work'->>'schedule_version')::bigint AS schedule_version,
       t.metadata->'fada_work'->>'native_task_id' AS native_task_id,
       t.metadata->'fada_work'->>'native_task_code' AS native_task_code,
       (t.metadata->'fada_work'->>'requires_publish')::bigint AS requires_publish
FROM public.team_tasks t JOIN fada_work.schema_state s ON t.tenant_id=s.tenant
JOIN fada_work.task_content private ON private.task_id=t.id
WHERE t.metadata ? 'fada_work';

ALTER VIEW fada_work.jobs ALTER revision SET DEFAULT 0;
ALTER VIEW fada_work.jobs ALTER draft SET DEFAULT '';
ALTER VIEW fada_work.jobs ALTER project_id SET DEFAULT 1;
ALTER VIEW fada_work.jobs ALTER priority SET DEFAULT 'Bình thường';
ALTER VIEW fada_work.jobs ALTER assignment_version SET DEFAULT 0;
ALTER VIEW fada_work.jobs ALTER schedule_version SET DEFAULT 0;
ALTER VIEW fada_work.jobs ALTER requires_publish SET DEFAULT 0;

CREATE FUNCTION fada_work.write_task() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, fada_work AS $$
DECLARE
    company uuid;
    project_team uuid;
    native_status text;
    member_id text;
    details jsonb;
BEGIN
    SELECT tenant INTO STRICT company FROM schema_state;
    IF TG_OP = 'DELETE' THEN
        DELETE FROM public.team_tasks WHERE id=OLD.id::uuid AND tenant_id=company AND metadata ? 'fada_work';
        RETURN OLD;
    END IF;
    IF NEW.id !~ '^[a-f0-9]{32}$' OR (TG_OP='UPDATE' AND NEW.id<>OLD.id) THEN
        RAISE EXCEPTION 'Invalid Fada task ID';
    END IF;
    native_status := CASE NEW.status
        WHEN 'Đã giao' THEN 'pending' WHEN 'Đang làm' THEN 'in_progress'
        WHEN 'Bị chặn' THEN 'blocked' WHEN 'Chờ duyệt' THEN 'in_review'
        WHEN 'Cần sửa' THEN 'in_progress' WHEN 'Đã duyệt' THEN 'completed'
        WHEN 'Hoàn thành' THEN 'completed' END;
    IF native_status IS NULL OR NEW.revision<0 OR NEW.assignment_version<0 OR NEW.schedule_version<0 THEN
        RAISE EXCEPTION 'Invalid Fada task state';
    END IF;
    SELECT team_id INTO project_team FROM project_teams WHERE project_id=NEW.project_id;
    IF project_team IS NULL THEN
        INSERT INTO public.agent_teams (id,tenant_id,name,lead_agent_id,created_by)
        SELECT gen_random_uuid(),company,p.name,a.id,'fada-workspace'
        FROM projects p CROSS JOIN public.agents a
        WHERE p.id=NEW.project_id AND a.tenant_id=company AND a.agent_key='fada-manager'
        RETURNING id INTO STRICT project_team;
        INSERT INTO project_teams VALUES (NEW.project_id,project_team);
    END IF;
    member_id := 'fada-' || substr(encode(sha256(convert_to(NEW.assignee,'UTF8')), 'hex'),1,24);
    details := to_jsonb(NEW) - 'title' - 'brief' - 'draft' - 'assignee';
    IF TG_OP = 'INSERT' THEN
        INSERT INTO public.team_tasks (id,tenant_id,team_id,subject,description,status,
                                      user_id,assignee_user_id,task_type,priority,metadata)
        VALUES (NEW.id::uuid,company,project_team,NEW.title,'/job/' || NEW.id,native_status,
                member_id,member_id,'fada-human',CASE WHEN NEW.priority='Cao' THEN 1 ELSE 0 END,
                jsonb_build_object('fada_work',details));
        INSERT INTO task_content VALUES (NEW.id::uuid,NEW.brief,NEW.draft,NEW.assignee);
    ELSE
        UPDATE public.team_tasks SET team_id=project_team,subject=NEW.title,
            status=native_status,user_id=member_id,assignee_user_id=member_id,
            priority=CASE WHEN NEW.priority='Cao' THEN 1 ELSE 0 END,
            metadata=jsonb_set(metadata,'{fada_work}',details),updated_at=statement_timestamp()
        WHERE id=NEW.id::uuid AND tenant_id=company AND metadata ? 'fada_work';
        IF NOT FOUND THEN RAISE EXCEPTION 'Fada task changed during update'; END IF;
        UPDATE task_content SET brief=NEW.brief,draft=NEW.draft,assignee=NEW.assignee WHERE task_id=NEW.id::uuid;
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER fada_task_api INSTEAD OF INSERT OR UPDATE OR DELETE ON fada_work.jobs
FOR EACH ROW EXECUTE FUNCTION fada_work.write_task();

CREATE FUNCTION fada_work.guard_task() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF current_user <> 'fada_work_owner' AND (
        (TG_OP <> 'INSERT' AND OLD.metadata ? 'fada_work') OR
        (TG_OP <> 'DELETE' AND NEW.metadata ? 'fada_work')
    ) THEN
        RAISE EXCEPTION 'Use Fada work API to modify this task' USING ERRCODE='42501';
    END IF;
    IF TG_OP='DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER fada_task_single_writer BEFORE INSERT OR UPDATE OR DELETE ON public.team_tasks
FOR EACH ROW EXECUTE FUNCTION fada_work.guard_task();

CREATE INDEX fada_work_jobs_id ON public.team_tasks ((metadata->'fada_work'->>'id'))
WHERE metadata ? 'fada_work';
