package pg

import (
	"context"
	"database/sql"
	"errors"
	"regexp"
	"strings"

	"github.com/google/uuid"
	"github.com/nextlevelbuilder/goclaw/internal/crypto"
	"github.com/nextlevelbuilder/goclaw/internal/providers"
	"github.com/nextlevelbuilder/goclaw/internal/store"
)

var fadaProviderOwner = regexp.MustCompile(`^fada-[0-9a-f]{24}$`)

var ErrFadaProviderUnavailable = errors.New("personal provider is unavailable")

// FadaPersonalProviderRef is safe to return to a caller. The API key and the
// internal registry name are deliberately absent.
type FadaPersonalProviderRef struct {
	ID          uuid.UUID `json:"id"`
	DisplayName string    `json:"display_name"`
	Kind        string    `json:"kind"`
	Generation  int64     `json:"generation"`
	Model       string    `json:"model,omitempty"`
	AgentID     string    `json:"agent_id,omitempty"`
}

const fadaProviderMember = `
	EXISTS (SELECT 1 FROM tenants t JOIN tenant_users u ON u.tenant_id = t.id
	        WHERE t.id = $1 AND t.slug = 'fada' AND t.status = 'active' AND u.user_id = $2::text)
`

func fadaProviderActor(ctx context.Context) (uuid.UUID, string, error) {
	tenant, user := store.TenantIDFromContext(ctx), store.UserIDFromContext(ctx)
	if tenant == uuid.Nil || !fadaProviderOwner.MatchString(user) || store.IsCrossTenant(ctx) {
		return uuid.Nil, "", ErrFadaProviderUnavailable
	}
	return tenant, user, nil
}

func fadaProviderHost(kind string) (string, bool) {
	for _, preset := range providers.FadaProviderPresets() {
		if preset.Kind == kind {
			return preset.Base, true
		}
	}
	return "", false
}

// SetFadaPersonalProvider stores an encrypted connection for the authenticated
// member. Revision updates are monotonic so a delayed callback cannot replace a
// newer connection or resurrect an earlier generation.
func (s *PGProviderStore) SetFadaPersonalProvider(ctx context.Context, display, kind, credential string, generation int64) (FadaPersonalProviderRef, error) {
	tenant, user, err := fadaProviderActor(ctx)
	base, valid := fadaProviderHost(kind)
	display = strings.TrimSpace(display)
	if err != nil || !valid || display == "" || len([]rune(display)) > 120 ||
		credential == "" || len(credential) > 2048 || generation <= 0 || s.encKey == "" {
		return FadaPersonalProviderRef{}, ErrFadaProviderUnavailable
	}
	sealed, err := crypto.Encrypt(credential, s.encKey)
	if err != nil {
		return FadaPersonalProviderRef{}, ErrFadaProviderUnavailable
	}
	var id uuid.UUID
	err = s.db.QueryRowContext(ctx, `
		INSERT INTO llm_providers
			(tenant_id, owner_user_id, name, display_name, provider_type, api_base, api_key,
			 fada_generation, enabled, settings)
		SELECT $1::uuid, $2::text, 'fada-personal-' || substr($2::text, 6), $3, 'openai_compat', $4, $5,
		       $6, true, jsonb_build_object('fada_kind', $7::text)
		WHERE `+fadaProviderMember+`
		ON CONFLICT (tenant_id, owner_user_id) WHERE owner_user_id IS NOT NULL
		DO UPDATE SET display_name = EXCLUDED.display_name, api_base = EXCLUDED.api_base,
			api_key = EXCLUDED.api_key, settings = EXCLUDED.settings, enabled = true,
			fada_generation = EXCLUDED.fada_generation, updated_at = now()
		WHERE llm_providers.fada_generation < EXCLUDED.fada_generation
		RETURNING id
	`, tenant, user, display, base, sealed, generation, kind).Scan(&id)
	if err != nil {
		return FadaPersonalProviderRef{}, ErrFadaProviderUnavailable
	}
	return FadaPersonalProviderRef{ID: id, DisplayName: display, Kind: kind, Generation: generation}, nil
}

// ReadFadaPersonalProvider only describes an enabled binding owned by this actor.
func (s *PGProviderStore) ReadFadaPersonalProvider(ctx context.Context) (FadaPersonalProviderRef, error) {
	tenant, user, err := fadaProviderActor(ctx)
	if err != nil {
		return FadaPersonalProviderRef{}, err
	}
	var ref FadaPersonalProviderRef
	err = s.db.QueryRowContext(ctx, `
		SELECT id, display_name, settings->>'fada_kind', fada_generation,
		COALESCE(settings->>'fada_model',''), COALESCE(settings->>'fada_agent_id','')
		FROM llm_providers WHERE tenant_id = $1 AND owner_user_id = $2 AND enabled
		AND `+fadaProviderMember, tenant, user).Scan(&ref.ID, &ref.DisplayName, &ref.Kind, &ref.Generation, &ref.Model, &ref.AgentID)
	if err != nil {
		return FadaPersonalProviderRef{}, ErrFadaProviderUnavailable
	}
	return ref, nil
}

// RevokeFadaPersonalProvider keeps a generation fence even if the original
// authentication callback has not written a connection yet.
func (s *PGProviderStore) RevokeFadaPersonalProvider(ctx context.Context, generation int64) error {
	tenant, user, err := fadaProviderActor(ctx)
	if err != nil || generation <= 0 {
		return ErrFadaProviderUnavailable
	}
	result, err := s.db.ExecContext(ctx, `
		INSERT INTO llm_providers (tenant_id, owner_user_id, name, provider_type, fada_generation, enabled)
		SELECT $1::uuid, $2::text, 'fada-personal-' || substr($2::text, 6), 'openai_compat', $3, false
		WHERE `+fadaProviderMember+`
		ON CONFLICT (tenant_id, owner_user_id) WHERE owner_user_id IS NOT NULL
		DO UPDATE SET enabled = false, api_key = NULL, fada_generation = EXCLUDED.fada_generation,
			updated_at = now()
		WHERE llm_providers.fada_generation <= EXCLUDED.fada_generation
	`, tenant, user, generation)
	if err != nil {
		return ErrFadaProviderUnavailable
	}
	if changed, err := result.RowsAffected(); err != nil || changed != 1 {
		var current int64
		if lookup := s.db.QueryRowContext(ctx, `
			SELECT fada_generation FROM llm_providers
			WHERE tenant_id = $1 AND owner_user_id = $2 AND `+fadaProviderMember, tenant, user).Scan(&current); lookup != nil || current <= generation {
			return ErrFadaProviderUnavailable
		}
	}
	return nil
}

// LoadFadaPersonalCredential reads fresh state for execution with an exact
// provider ID and generation. Store callers must never put this in the legacy
// tenant-wide registry or use it as a fallback.
func (s *PGProviderStore) LoadFadaPersonalCredential(ctx context.Context, id uuid.UUID, generation int64) (base, credential string, err error) {
	tenant, user, err := fadaProviderActor(ctx)
	if err != nil || s.encKey == "" {
		return "", "", ErrFadaProviderUnavailable
	}
	var kind string
	var sealed sql.NullString
	err = s.db.QueryRowContext(ctx, `
		SELECT api_base, api_key, settings->>'fada_kind' FROM llm_providers
		WHERE tenant_id = $1 AND owner_user_id = $2 AND id = $3 AND fada_generation = $4
		AND enabled AND `+fadaProviderMember, tenant, user, id, generation).Scan(&base, &sealed, &kind)
	allowed, valid := fadaProviderHost(kind)
	if err != nil || !valid || base != allowed || !sealed.Valid || sealed.String == "" {
		return "", "", ErrFadaProviderUnavailable
	}
	credential, err = crypto.Decrypt(sealed.String, s.encKey)
	if err != nil || credential == "" {
		return "", "", ErrFadaProviderUnavailable
	}
	return base, credential, nil
}

func (s *PGProviderStore) SetFadaPersonalPreference(ctx context.Context, id uuid.UUID, generation int64, model, agent string) error {
	tenant, user, err := fadaProviderActor(ctx)
	if err != nil {
		return err
	}
	result, err := s.db.ExecContext(ctx, `
        UPDATE llm_providers SET settings = settings || jsonb_strip_nulls(jsonb_build_object(
            'fada_model', NULLIF($5::text,''), 'fada_agent_id', NULLIF($6::text,''))), updated_at=now()
        WHERE tenant_id=$1 AND owner_user_id=$2 AND id=$3 AND fada_generation=$4 AND enabled
        AND `+fadaProviderMember, tenant, user, id, generation, model, agent)
	if err != nil {
		return ErrFadaProviderUnavailable
	}
	if changed, err := result.RowsAffected(); err != nil || changed != 1 {
		return ErrFadaProviderUnavailable
	}
	return nil
}
