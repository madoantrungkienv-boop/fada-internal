package http

import (
	"context"
	"net/http"
	"slices"
	"time"

	"github.com/nextlevelbuilder/goclaw/internal/permissions"
	"github.com/nextlevelbuilder/goclaw/internal/store"
)

type fadaMemberCreateKey struct{}

// fadaMemberCreate extends only the two resource creation routes. The native
// handlers retain their normal administrator path and their existing validators.
func fadaMemberCreate(admin, member http.HandlerFunc) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		if !store.FadaBrowserPairingEnabled() {
			admin(w, r)
			return
		}
		auth := resolveAuth(r)
		if !auth.Authenticated || auth.TenantSlug != "fada" || auth.Role != permissions.RoleOperator || pkgTenantCache == nil {
			admin(w, r)
			return
		}
		user := auth.PairedUserID
		if user == "" && auth.KeyData != nil && pkgAPIKeyCache != nil {
			key, err := pkgAPIKeyCache.store.Get(r.Context(), auth.KeyData.ID)
			if err == nil && key != nil && !key.Revoked && key.KeyHash == auth.KeyData.KeyHash &&
				key.TenantID == auth.TenantID && key.OwnerID == auth.KeyData.OwnerID &&
				slices.Equal(key.Scopes, auth.KeyData.Scopes) && (key.ExpiresAt == nil || key.ExpiresAt.After(time.Now())) {
				user = key.OwnerID
			}
		}
		role, err := pkgTenantCache.store.GetUserRole(r.Context(), auth.TenantID, user)
		if user == "" || err != nil || (role != store.TenantRoleMember && role != store.TenantRoleOperator &&
			role != store.TenantRoleAdmin && role != store.TenantRoleOwner) {
			fadaWorkError(w, http.StatusForbidden, "fada_member_required")
			return
		}
		ctx := enrichContext(r.Context(), r, auth)
		ctx = store.WithUserID(ctx, user)
		ctx = context.WithValue(ctx, fadaMemberCreateKey{}, true)
		member(w, r.WithContext(ctx))
	}
}
