DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM llm_providers WHERE owner_user_id IS NOT NULL) THEN
        RAISE EXCEPTION 'backup and remove personal provider bindings before reverting their schema';
    END IF;
END;
$$;
DROP TRIGGER fada_provider_scope_immutable ON llm_providers;
DROP FUNCTION fada_provider_scope_immutable();
DROP INDEX llm_providers_fada_owner_idx;
ALTER TABLE llm_providers
    DROP CONSTRAINT llm_providers_fada_owner_scope,
    DROP CONSTRAINT llm_providers_fada_owner_membership,
    DROP COLUMN fada_generation,
    DROP COLUMN owner_user_id;
