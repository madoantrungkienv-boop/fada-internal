ALTER TABLE llm_providers
    ADD COLUMN owner_user_id VARCHAR(255),
    ADD COLUMN fada_generation BIGINT,
    ADD CONSTRAINT llm_providers_fada_owner_membership
        FOREIGN KEY (tenant_id, owner_user_id)
        REFERENCES tenant_users (tenant_id, user_id) ON DELETE CASCADE,
    ADD CONSTRAINT llm_providers_fada_owner_scope CHECK (
        (owner_user_id IS NULL AND fada_generation IS NULL AND name NOT LIKE 'fada-personal-%')
        OR (owner_user_id IS NOT NULL AND owner_user_id ~ '^fada-[0-9a-f]{24}$'
            AND name LIKE 'fada-personal-%' AND provider_type = 'openai_compat'
            AND fada_generation IS NOT NULL AND fada_generation > 0)
    ) NOT VALID;

-- Keep the existing (tenant_id, name) conflict target and all UUID foreign keys.
-- Different owners can use the same display_name. A name is an internal identifier.
CREATE UNIQUE INDEX llm_providers_fada_owner_idx
    ON llm_providers (tenant_id, owner_user_id) WHERE owner_user_id IS NOT NULL;

-- A personal credential must never become a company credential through an update.
CREATE FUNCTION fada_provider_scope_immutable() RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.owner_user_id IS DISTINCT FROM NEW.owner_user_id
       OR (OLD.owner_user_id IS NOT NULL
           AND (OLD.tenant_id IS DISTINCT FROM NEW.tenant_id OR OLD.name IS DISTINCT FROM NEW.name)) THEN
        RAISE EXCEPTION 'provider ownership is immutable';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER fada_provider_scope_immutable
    BEFORE UPDATE ON llm_providers
    FOR EACH ROW EXECUTE FUNCTION fada_provider_scope_immutable();
