package http

import (
	"context"
	"net/http"
	"strings"
	"time"

	"github.com/google/uuid"
	"github.com/nextlevelbuilder/goclaw/internal/permissions"
	"github.com/nextlevelbuilder/goclaw/internal/providerresolve"
	"github.com/nextlevelbuilder/goclaw/internal/providers"
	"github.com/nextlevelbuilder/goclaw/internal/store"
)

func (h fadaWorkHandler) registerAI(mux *http.ServeMux, base string) {
	if h.personal == nil || h.personal.work == nil {
		return
	}
	mux.HandleFunc("GET "+base+"/model", h.protect(h.modelStatus))
	mux.HandleFunc("PUT "+base+"/model", h.protect(h.connectModel))
	mux.HandleFunc("GET "+base+"/model/catalog", h.protect(h.personalModelCatalog))
	mux.HandleFunc("GET "+base+"/model/providers", h.protect(h.personalProviderPresets))
	mux.HandleFunc("POST "+base+"/model/openrouter/start", h.protect(h.startOpenRouter))
	mux.HandleFunc("POST "+base+"/model/openrouter/exchange", h.protect(h.exchangeOpenRouter))
	mux.HandleFunc("PATCH "+base+"/model", h.protect(h.choosePersonalModel))
	mux.HandleFunc("DELETE "+base+"/model", h.protect(h.disconnectModel))
	mux.HandleFunc("GET "+base+"/agents", h.protect(h.listAgents))
	mux.HandleFunc("GET "+base+"/skills", h.protect(h.listSkills))
	mux.HandleFunc("POST "+base+"/{id}/run", h.protect(h.run))
}

func (user fadaWorkUser) runtimeContext(ctx context.Context) context.Context {
	ctx = store.WithTenantID(ctx, user.tenant)
	ctx = store.WithTenantSlug(ctx, "fada")
	ctx = store.WithRole(ctx, string(permissions.RoleOperator))
	return store.WithUserID(ctx, user.id)
}

func (h *FadaPersonalHandler) ResolveBrowserChat(ctx context.Context, id uuid.UUID, active func(context.Context) bool) (providers.Provider, string, error) {
	if h.work == nil || id == uuid.Nil {
		return nil, "", providerresolve.ErrFadaPersonalUnavailable
	}
	allowed := func(ctx context.Context) bool {
		if !active(ctx) {
			return false
		}
		ag, err := h.work.selectAgent(ctx, id)
		return err == nil && ag.Provider == "fada-task-personal" && ag.OwnerID == store.UserIDFromContext(ctx)
	}
	ref, err := h.personal.ReadFadaPersonalProvider(ctx)
	if err != nil || ref.Model == "" {
		return nil, "", providerresolve.ErrFadaPersonalUnavailable
	}
	provider, _, err := providerresolve.NewFadaPersonalProvider(ctx, h.personal, allowed, ref.ID, ref.Generation, ref.Model, false)
	return provider, ref.Model, err
}

func (h fadaWorkHandler) modelStatus(w http.ResponseWriter, r *http.Request, user fadaWorkUser) {
	ref, err := h.personal.personal.ReadFadaPersonalProvider(user.runtimeContext(r.Context()))
	label := ""
	for _, preset := range providers.FadaProviderPresets() {
		if preset.Kind == ref.Kind {
			label = preset.Label
			break
		}
	}
	writeJSON(w, http.StatusOK, map[string]any{"connected": err == nil, "kind": ref.Kind, "provider_label": label, "model": ref.Model, "agent_id": ref.AgentID})
}

func (h fadaWorkHandler) connectModel(w http.ResponseWriter, r *http.Request, user fadaWorkUser) {
	var input struct {
		Kind       string `json:"kind"`
		Credential string `json:"credential"`
	}
	if !fadaWorkBody(w, r, &input) {
		return
	}
	_, err := h.personal.personal.SetFadaPersonalProvider(user.runtimeContext(r.Context()), "Model cá nhân",
		input.Kind, strings.TrimSpace(input.Credential), time.Now().UnixNano())
	if err != nil {
		fadaWorkError(w, http.StatusBadRequest, "model_connection_failed")
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"connected": true, "kind": input.Kind})
}

func (h fadaWorkHandler) disconnectModel(w http.ResponseWriter, r *http.Request, user fadaWorkUser) {
	if err := h.personal.personal.RevokeFadaPersonalProvider(user.runtimeContext(r.Context()), time.Now().UnixNano()); err != nil {
		fadaWorkError(w, http.StatusConflict, "model_disconnect_failed")
		return
	}
	writeJSON(w, http.StatusOK, map[string]bool{"connected": false})
}

func (h fadaWorkHandler) listAgents(w http.ResponseWriter, r *http.Request, user fadaWorkUser) {
	ctx := user.runtimeContext(r.Context())
	agents, err := h.personal.work.agents.ListAccessible(ctx, user.id)
	if err != nil {
		fadaWorkError(w, http.StatusInternalServerError, "agents_unavailable")
		return
	}
	items := []fadaResource{}
	for _, agent := range agents {
		if agent.TenantID == user.tenant && agent.Status == store.AgentStatusActive {
			name := agent.DisplayName
			if name == "" {
				name = agent.AgentKey
			}
			items = append(items, fadaResource{ID: agent.ID.String(), Name: name})
		}
	}
	writeJSON(w, http.StatusOK, items)
}

func (h fadaWorkHandler) listSkills(w http.ResponseWriter, r *http.Request, user fadaWorkUser) {
	ctx := user.runtimeContext(r.Context())
	id, idErr := uuid.Parse(r.URL.Query().Get("agent"))
	if idErr != nil {
		fadaWorkError(w, http.StatusBadRequest, "select_agent")
		return
	}
	if _, err := h.personal.work.selectAgent(ctx, id); err != nil {
		fadaWorkError(w, http.StatusNotFound, "agent_unavailable")
		return
	}
	skills, err := h.personal.work.access.ListAccessible(ctx, id, user.id)
	if err != nil {
		fadaWorkError(w, http.StatusInternalServerError, "skills_unavailable")
		return
	}
	items := []fadaResource{}
	for _, skill := range skills {
		if h.personal.work.availableTaskSkill(ctx, skill.Slug) {
			items = append(items, fadaResource{ID: skill.Slug, Name: skill.Name})
		}
	}
	writeJSON(w, http.StatusOK, items)
}

func (h fadaWorkHandler) run(w http.ResponseWriter, r *http.Request, user fadaWorkUser) {
	var input struct {
		Agent    uuid.UUID `json:"agent"`
		Skill    string    `json:"skill"`
		Model    string    `json:"model"`
		Revision int       `json:"revision"`
	}
	if !fadaWorkBody(w, r, &input) {
		return
	}
	item, err := h.item(r.Context(), r.PathValue("id"), user)
	if err != nil || item.Assignee != user.id || item.Revision != input.Revision ||
		(item.Status != "in_progress" && item.Status != "changes_requested") {
		fadaWorkError(w, http.StatusConflict, "task_changed_or_unavailable")
		return
	}
	ctx := user.runtimeContext(r.Context())
	work := h.personal.work
	agent, err := work.selectAgent(ctx, input.Agent)
	if err != nil || !work.taskSkillAllowed(ctx, input.Agent, input.Skill) {
		fadaWorkError(w, http.StatusForbidden, "resource_unavailable")
		return
	}
	ref, err := h.personal.personal.ReadFadaPersonalProvider(ctx)
	if err != nil {
		fadaWorkError(w, http.StatusConflict, "connect_personal_model")
		return
	}
	model := strings.TrimSpace(input.Model)
	if model == "" {
		model = ref.Model
	}
	authorize := func(ctx context.Context) bool {
		current, ok := h.identity(r.WithContext(ctx))
		if !ok || current.id != user.id || current.tenant != user.tenant {
			return false
		}
		latest, err := h.item(ctx, item.ID.String(), current)
		if err != nil || latest.Revision != item.Revision || latest.Assignee != user.id {
			return false
		}
		_, err = work.selectAgent(ctx, input.Agent)
		return err == nil && work.taskSkillAllowed(ctx, input.Agent, input.Skill)
	}
	provider, recheck, err := providerresolve.NewFadaPersonalProvider(ctx, h.personal.personal, authorize,
		ref.ID, ref.Generation, model, false)
	if err != nil {
		fadaWorkError(w, http.StatusConflict, "personal_model_unavailable")
		return
	}
	result, err := work.runAgent(ctx, fadaWorkRun{
		AgentID: input.Agent, TaskID: item.ID, Model: model, Skill: input.Skill,
		Message: item.Subject + "\n\n" + item.Brief,
	}, agent, provider)
	if err != nil || result == nil || recheck(ctx) != nil {
		fadaWorkError(w, http.StatusBadGateway, "personal_model_failed")
		return
	}
	writeJSON(w, http.StatusOK, map[string]string{"content": result.Content})
}

func (f *fadaWorkRuntime) availableTaskSkill(ctx context.Context, slug string) bool {
	entry, ok := f.skills.GetSkill(ctx, slug)
	return ok && entry.Slug == slug && entry.Enabled && entry.Status == "active"
}

func (f *fadaWorkRuntime) taskSkillAllowed(ctx context.Context, agentID uuid.UUID, slug string) bool {
	return slug == "" || (f.availableTaskSkill(ctx, slug) && f.skillAllowed(ctx, agentID, slug))
}
