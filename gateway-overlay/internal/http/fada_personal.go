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
	work     *fadaWorkRuntime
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
	h.registerWorkRoutes(bind, input, send, base)
	mux.HandleFunc("POST "+base+"/revoke-owner", func(w http.ResponseWriter, r *http.Request) {
		auth := resolveAuth(r)
		if pkgGatewayToken == "" || !tokenMatch(extractBearerToken(r), pkgGatewayToken) ||
			auth.Role != permissions.RoleOwner || auth.TenantSlug != "fada" || extractUserID(r) != "system" {
			writeJSON(w, http.StatusForbidden, map[string]string{"error": "revocation scope is unavailable"})
			return
		}
		var body struct {
			Owner      string `json:"owner"`
			Generation int64  `json:"generation"`
		}
		if !input(w, r, &body) {
			return
		}
		ctx := store.WithUserID(enrichContext(r.Context(), r, auth), body.Owner)
		send(w, map[string]bool{"revoked": true}, h.personal.RevokeFadaPersonalProvider(ctx, body.Generation))
	})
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
	bind("POST "+base+"/run", func(w http.ResponseWriter, r *http.Request, authorize func(context.Context) bool) {
		var body struct {
			ProviderID uuid.UUID           `json:"provider_id"`
			Generation int64               `json:"generation"`
			Model      string              `json:"model"`
			Messages   []providers.Message `json:"messages"`
			TaskReader bool                `json:"task_reader"`
		}
		if !input(w, r, &body) {
			return
		}
		var tools []providers.ToolDefinition
		if body.TaskReader {
			tools = []providers.ToolDefinition{{Type: "function", Function: &providers.ToolFunctionSchema{
				Name: "read_current_task", Description: "Read the authorized task brief and state.",
				Parameters: map[string]any{"type": "object", "properties": map[string]any{}, "additionalProperties": false},
			}}}
		}
		response, err := providerresolve.RunFadaPersonalChat(r.Context(), h.personal, authorize, body.ProviderID, body.Generation,
			body.Model, body.Messages, tools)
		if err != nil {
			send(w, nil, err)
			return
		}
		send(w, struct {
			Content   string               `json:"content"`
			Usage     *providers.Usage     `json:"usage,omitempty"`
			ToolCalls []providers.ToolCall `json:"tool_calls,omitempty"`
		}{response.Content, response.Usage, response.ToolCalls}, nil)
	})
}
