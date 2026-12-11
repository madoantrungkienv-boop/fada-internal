package http

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"regexp"
	"slices"
	"strings"
	"time"

	"github.com/google/uuid"
	"github.com/nextlevelbuilder/goclaw/internal/providerresolve"
	"github.com/nextlevelbuilder/goclaw/internal/providers"
)

type fadaProviderPreferences interface {
	SetFadaPersonalPreference(context.Context, uuid.UUID, int64, string, string) error
}

var fadaCatalogModel = regexp.MustCompile(`^[A-Za-z0-9_.:-]+(?:/[A-Za-z0-9_.:-]+)*$`)

func (h fadaWorkHandler) personalProviderPresets(w http.ResponseWriter, _ *http.Request, _ fadaWorkUser) {
	writeJSON(w, http.StatusOK, providers.FadaProviderPresets())
}

func fadaModelHTTPClient() *http.Client {
	client := providers.NewDefaultHTTPClient()
	client.CheckRedirect = func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }
	return client
}

func (h fadaWorkHandler) currentFadaActor(ctx context.Context, r *http.Request, user fadaWorkUser) bool {
	actor, ok := h.identity(r.WithContext(ctx))
	return ok && actor.id == user.id && actor.tenant == user.tenant
}

func (h fadaWorkHandler) personalModelCatalog(w http.ResponseWriter, r *http.Request, user fadaWorkUser) {
	ctx, cancel := context.WithTimeout(user.runtimeContext(r.Context()), 12*time.Second)
	defer cancel()
	ref, err := h.personal.personal.ReadFadaPersonalProvider(ctx)
	if err != nil {
		fadaWorkError(w, http.StatusConflict, "connect_personal_model")
		return
	}
	base, credential, err := h.personal.personal.LoadFadaPersonalCredential(ctx, ref.ID, ref.Generation)
	if err != nil {
		fadaWorkError(w, http.StatusConflict, "connect_personal_model")
		return
	}
	catalogURL := base + "/models"
	anthropic := ref.Kind == "anthropic_native"
	switch ref.Kind {
	case "anthropic_native":
		catalogURL += "?limit=100"
	case "cohere":
		catalogURL = "https://api.cohere.ai/v1/models?endpoint=chat&page_size=1000"
	case "ollama_cloud":
		catalogURL = "https://ollama.com/api/tags"
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, catalogURL, nil)
	if err != nil {
		fadaWorkError(w, http.StatusBadGateway, "model_catalog_unavailable")
		return
	}
	if anthropic {
		req.Header.Set("x-api-key", credential)
		req.Header.Set("anthropic-version", "2023-06-01")
	} else {
		req.Header.Set("Authorization", "Bearer "+credential)
	}
	resp, err := fadaModelHTTPClient().Do(req)
	if err != nil {
		fadaWorkError(w, http.StatusBadGateway, "model_catalog_unavailable")
		return
	}
	defer resp.Body.Close()
	var catalog struct {
		Data []struct {
			ID string `json:"id"`
		} `json:"data"`
		Models []struct {
			Name       string `json:"name"`
			Deprecated bool   `json:"is_deprecated"`
		} `json:"models"`
	}
	if resp.StatusCode != http.StatusOK || json.NewDecoder(io.LimitReader(resp.Body, 8<<20)).Decode(&catalog) != nil {
		fadaWorkError(w, http.StatusBadGateway, "model_catalog_unavailable")
		return
	}
	if !h.currentFadaActor(ctx, r, user) {
		fadaWorkError(w, http.StatusForbidden, "workspace_access_denied")
		return
	}
	current, err := h.personal.personal.ReadFadaPersonalProvider(ctx)
	if err != nil || current.ID != ref.ID || current.Generation != ref.Generation {
		fadaWorkError(w, http.StatusConflict, "connect_personal_model")
		return
	}
	ids := []string{}
	for _, model := range catalog.Data {
		if len(model.ID) <= 128 && fadaCatalogModel.MatchString(model.ID) {
			ids = append(ids, model.ID)
		}
	}
	for _, model := range catalog.Models {
		if !model.Deprecated && len(model.Name) <= 128 && fadaCatalogModel.MatchString(model.Name) {
			ids = append(ids, model.Name)
		}
	}
	slices.Sort(ids)
	writeJSON(w, http.StatusOK, slices.Compact(ids))
}

func (h fadaWorkHandler) choosePersonalModel(w http.ResponseWriter, r *http.Request, user fadaWorkUser) {
	var input struct {
		Model   string    `json:"model"`
		AgentID uuid.UUID `json:"agent_id"`
	}
	if !fadaWorkBody(w, r, &input) {
		return
	}
	model := strings.TrimSpace(input.Model)
	hasAgent := input.AgentID != uuid.Nil
	if (model != "" && hasAgent) || (model == "" && !hasAgent) ||
		(model != "" && (len(model) > 128 || !fadaCatalogModel.MatchString(model))) {
		fadaWorkError(w, http.StatusBadRequest, "invalid_preference")
		return
	}
	prefs, ok := h.personal.personal.(fadaProviderPreferences)
	ctx, cancel := context.WithTimeout(user.runtimeContext(r.Context()), 25*time.Second)
	defer cancel()
	ref, err := h.personal.personal.ReadFadaPersonalProvider(ctx)
	if !ok || err != nil {
		fadaWorkError(w, http.StatusConflict, "connect_personal_model")
		return
	}
	var agentID string
	if hasAgent {
		if ref.Model == "" {
			fadaWorkError(w, http.StatusConflict, "verify_model_first")
			return
		}
		if _, err := h.personal.work.selectAgent(ctx, input.AgentID); err != nil {
			fadaWorkError(w, http.StatusForbidden, "resource_unavailable")
			return
		}
		agentID = input.AgentID.String()
	} else {
		authorize := func(ctx context.Context) bool { return h.currentFadaActor(ctx, r, user) }
		provider, recheck, err := providerresolve.NewFadaPersonalProvider(ctx, h.personal.personal, authorize,
			ref.ID, ref.Generation, model, true)
		if err != nil {
			fadaWorkError(w, http.StatusConflict, "personal_model_unavailable")
			return
		}
		reply, err := provider.Chat(ctx, providers.ChatRequest{
			Model: model, Options: map[string]any{providers.OptMaxTokens: 128}, Messages: []providers.Message{{Role: "user", Content: "Reply with OK only."}},
		})
		if err != nil || reply == nil || strings.TrimSpace(reply.Content) == "" || recheck(ctx) != nil {
			fadaWorkError(w, http.StatusBadGateway, "personal_model_failed")
			return
		}
	}
	if !h.currentFadaActor(ctx, r, user) ||
		prefs.SetFadaPersonalPreference(ctx, ref.ID, ref.Generation, model, agentID) != nil {
		fadaWorkError(w, http.StatusConflict, "preference_not_saved")
		return
	}
	writeJSON(w, http.StatusOK, map[string]bool{"saved": true})
}
