package http

import (
	"context"
	"encoding/json"
	"net/http"
	"slices"
	"time"

	"github.com/google/uuid"
	"github.com/nextlevelbuilder/goclaw/internal/permissions"
	"github.com/nextlevelbuilder/goclaw/internal/providerresolve"
	"github.com/nextlevelbuilder/goclaw/internal/providers"
	"github.com/nextlevelbuilder/goclaw/internal/store"
	"github.com/nextlevelbuilder/goclaw/internal/store/pg"
)

type fadaPersonalProviders interface {
	providerresolve.FadaCredentialStore
	SetFadaPersonalProvider(context.Context, string, string, string, int64) (pg.FadaPersonalProviderRef, error)
	ReadFadaPersonalProvider(context.Context) (pg.FadaPersonalProviderRef, error)
	RevokeFadaPersonalProvider(context.Context, int64) error
}

func isFadaPersonalCapability(auth authResult, now time.Time) bool {
	key := auth.KeyData
	return auth.Authenticated && auth.Role == permissions.RoleOperator && auth.TenantSlug == "fada" &&
		key != nil && key.TenantID != uuid.Nil && key.TenantID == auth.TenantID &&
		key.Name == "fada-company-runtime" && key.CreatedBy == "system" && key.OwnerID != "" && !key.Revoked &&
		key.ExpiresAt != nil && key.ExpiresAt.After(now) && key.ExpiresAt.Sub(now) <= 2*time.Minute &&
		slices.Equal(key.Scopes, []string{"operator.write"})
}

type FadaPersonalHandler struct {
	personal fadaPersonalProviders
	keys     store.APIKeyStore
}

func NewFadaPersonalHandler(personal fadaPersonalProviders, keys store.APIKeyStore) *FadaPersonalHandler {
	return &FadaPersonalHandler{personal: personal, keys: keys}
}

func (h *FadaPersonalHandler) RegisterRoutes(mux *http.ServeMux) {
	if h.keys == nil {
		return
	}
	bind := func(pattern string, handler func(http.ResponseWriter, *http.Request, func(context.Context) bool)) {
		mux.HandleFunc(pattern, func(w http.ResponseWriter, r *http.Request) {
			w.Header().Set("Cache-Control", "no-store")
			auth := resolveAuth(r)
			if !isFadaPersonalCapability(auth, time.Now()) {
				writeJSON(w, http.StatusForbidden, map[string]string{"error": "personal model scope is unavailable"})
				return
			}
			authorize := func(ctx context.Context) bool {
				// The standard auth cache can outlive a revocation event.
				key, err := h.keys.Get(ctx, auth.KeyData.ID)
				if err != nil || key == nil || key.OwnerID != auth.KeyData.OwnerID || key.KeyHash != auth.KeyData.KeyHash {
					return false
				}
				checked := auth
				checked.KeyData = key
				return isFadaPersonalCapability(checked, time.Now())
			}
			if !authorize(r.Context()) {
				writeJSON(w, http.StatusForbidden, map[string]string{"error": "personal model scope is unavailable"})
				return
			}
			handler(w, r.WithContext(enrichContext(r.Context(), r, auth)), authorize)
		})
	}
	input := func(w http.ResponseWriter, r *http.Request, dest any) bool {
		decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 128<<10))
		decoder.DisallowUnknownFields()
		if err := decoder.Decode(dest); err != nil {
			writeJSON(w, http.StatusBadRequest, map[string]string{"error": "invalid personal model request"})
			return false
		}
		return true
	}
	send := func(w http.ResponseWriter, value any, err error) {
		if err != nil {
			writeJSON(w, http.StatusConflict, map[string]string{"error": "personal model is unavailable"})
			return
		}
		writeJSON(w, http.StatusOK, value)
	}
	const base = "/v1/fada-runtime/personal"
	bind("GET "+base, func(w http.ResponseWriter, r *http.Request, _ func(context.Context) bool) {
		ref, err := h.personal.ReadFadaPersonalProvider(r.Context())
		send(w, ref, err)
	})
	bind("PUT "+base, func(w http.ResponseWriter, r *http.Request, _ func(context.Context) bool) {
		var body struct {
			DisplayName string `json:"display_name"`
			Kind        string `json:"kind"`
			Credential  string `json:"credential"`
			Generation  int64  `json:"generation"`
		}
		if !input(w, r, &body) {
			return
		}
		ref, err := h.personal.SetFadaPersonalProvider(r.Context(), body.DisplayName, body.Kind, body.Credential, body.Generation)
		send(w, ref, err)
	})
	bind("POST "+base+"/revoke", func(w http.ResponseWriter, r *http.Request, _ func(context.Context) bool) {
		var body struct {
			Generation int64 `json:"generation"`
		}
		if !input(w, r, &body) {
			return
		}
		send(w, map[string]bool{"revoked": true}, h.personal.RevokeFadaPersonalProvider(r.Context(), body.Generation))
	})
	bind("POST "+base+"/run", func(w http.ResponseWriter, r *http.Request, authorize func(context.Context) bool) {
		var body struct {
			ProviderID uuid.UUID `json:"provider_id"`
			Generation int64     `json:"generation"`
			Model      string    `json:"model"`
			Prompt     string    `json:"prompt"`
		}
		if !input(w, r, &body) {
			return
		}
		response, err := providerresolve.RunFadaPersonalChat(r.Context(), h.personal, authorize, body.ProviderID, body.Generation,
			body.Model, []providers.Message{{Role: "user", Content: body.Prompt}})
		if err != nil {
			send(w, nil, err)
			return
		}
		send(w, struct {
			Content string           `json:"content"`
			Usage   *providers.Usage `json:"usage,omitempty"`
		}{response.Content, response.Usage}, nil)
	})
}
