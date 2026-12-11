package http

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"net/http"
	"slices"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/google/uuid"
	"github.com/nextlevelbuilder/goclaw/internal/permissions"
	"github.com/nextlevelbuilder/goclaw/internal/store"
)

type fadaWorkUser struct {
	id             string
	tenant         uuid.UUID
	lead           bool
	manageAccounts bool
}

type fadaWorkItem struct {
	ID       uuid.UUID `json:"id"`
	Subject  string    `json:"subject"`
	Brief    string    `json:"brief"`
	Assignee string    `json:"assignee"`
	Due      time.Time `json:"due_at"`
	Status   string    `json:"status"`
	Revision int       `json:"revision"`
}

type fadaWorkEvent struct {
	Revision int       `json:"revision"`
	Action   string    `json:"action"`
	Actor    string    `json:"actor"`
	Content  string    `json:"content"`
	At       time.Time `json:"at"`
}

type fadaWorkHandler struct {
	db       *sql.DB
	tenants  store.TenantStore
	keys     store.APIKeyStore
	personal *FadaPersonalHandler
}

func RegisterFadaWork(mux *http.ServeMux, db *sql.DB, tenants store.TenantStore, keys store.APIKeyStore, personal *FadaPersonalHandler) {
	if db == nil || tenants == nil || keys == nil {
		return
	}
	h := fadaWorkHandler{db: db, tenants: tenants, keys: keys, personal: personal}
	const base = "/v1/fada-work"
	mux.HandleFunc("GET "+base, h.protect(h.board))
	mux.HandleFunc("POST "+base, h.protect(h.assign))
	mux.HandleFunc("GET "+base+"/{id}", h.protect(h.detail))
	mux.HandleFunc("POST "+base+"/{id}", h.protect(h.transition))
	h.registerAI(mux, base)
	h.registerAccounts(mux, base)
	h.registerProfile(mux, base)
}

func fadaWorkError(w http.ResponseWriter, status int, code string) {
	writeJSON(w, status, map[string]string{"error": code})
}

func (h fadaWorkHandler) protect(next func(http.ResponseWriter, *http.Request, fadaWorkUser)) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Cache-Control", "no-store")
		user, ok := h.identity(r)
		if !ok {
			fadaWorkError(w, http.StatusForbidden, "workspace_access_denied")
			return
		}
		next(w, r, user)
	}
}

func (h fadaWorkHandler) identity(r *http.Request) (fadaWorkUser, bool) {
	ctx := r.Context()
	auth := resolveAuth(r)
	if !auth.Authenticated {
		return fadaWorkUser{}, false
	}
	company, err := h.tenants.GetTenantBySlug(ctx, "fada")
	if err != nil || company == nil || company.Status != store.TenantStatusActive {
		return fadaWorkUser{}, false
	}
	if pkgGatewayToken != "" && auth.Role == permissions.RoleOwner && tokenMatch(extractBearerToken(r), pkgGatewayToken) {
		return fadaWorkUser{id: extractUserID(r), tenant: company.ID, lead: true, manageAccounts: true}, true
	}
	ownerID := auth.PairedUserID
	if ownerID == "" {
		var ok bool
		ownerID, ok = h.apiKeyOwner(ctx, auth, company.ID)
		if !ok {
			return fadaWorkUser{}, false
		}
	}
	if auth.TenantID != company.ID {
		return fadaWorkUser{}, false
	}
	role, err := h.tenants.GetUserRole(ctx, company.ID, ownerID)
	if err != nil {
		return fadaWorkUser{}, false
	}
	user := fadaWorkUser{id: ownerID, tenant: company.ID}
	switch role {
	case store.TenantRoleOwner:
		user.lead = true
		user.manageAccounts = auth.PairedUserID != ""
	case store.TenantRoleAdmin:
		user.lead = true
	case store.TenantRoleOperator, store.TenantRoleMember:
	default:
		return fadaWorkUser{}, false
	}
	return user, true
}

func (h fadaWorkHandler) apiKeyOwner(ctx context.Context, auth authResult, tenant uuid.UUID) (string, bool) {
	if auth.KeyData == nil || auth.KeyData.OwnerID == "" || auth.TenantID != tenant ||
		!permissions.HasMinRole(auth.Role, permissions.RoleOperator) {
		return "", false
	}
	key, err := h.keys.Get(ctx, auth.KeyData.ID)
	if err != nil || key == nil || key.TenantID != tenant || key.OwnerID != auth.KeyData.OwnerID ||
		key.Revoked || key.KeyHash != auth.KeyData.KeyHash ||
		(key.ExpiresAt != nil && !key.ExpiresAt.After(time.Now())) ||
		!slices.Equal(key.Scopes, auth.KeyData.Scopes) {
		return "", false
	}
	return key.OwnerID, true
}

const fadaWorkColumns = "id, subject, brief, assignee, due_at, status, revision"

func readFadaWorkItem(row interface{ Scan(...any) error }) (fadaWorkItem, error) {
	var task fadaWorkItem
	err := row.Scan(&task.ID, &task.Subject, &task.Brief, &task.Assignee, &task.Due, &task.Status, &task.Revision)
	return task, err
}

func (h fadaWorkHandler) board(w http.ResponseWriter, r *http.Request, user fadaWorkUser) {
	rows, err := h.db.QueryContext(r.Context(), `SELECT `+fadaWorkColumns+`
        FROM fada_work_items WHERE tenant_id = $1 AND ($2 OR assignee = $3)
        ORDER BY (status = 'submitted') DESC, (status <> 'approved' AND due_at < now()) DESC, due_at, id`,
		user.tenant, user.lead, user.id)
	if err != nil {
		fadaWorkError(w, http.StatusInternalServerError, "board_unavailable")
		return
	}
	defer rows.Close()
	items := []fadaWorkItem{}
	for rows.Next() {
		item, err := readFadaWorkItem(rows)
		if err != nil {
			fadaWorkError(w, http.StatusInternalServerError, "board_unavailable")
			return
		}
		items = append(items, item)
	}
	if rows.Err() != nil {
		fadaWorkError(w, http.StatusInternalServerError, "board_unavailable")
		return
	}
	members := []store.TenantUserData{}
	if user.lead {
		list, err := h.tenants.ListUsers(r.Context(), user.tenant)
		if err != nil {
			fadaWorkError(w, http.StatusInternalServerError, "board_unavailable")
			return
		}
		for _, member := range list {
			if member.Role == store.TenantRoleMember || member.Role == store.TenantRoleOperator {
				members = append(members, store.TenantUserData{UserID: member.UserID, DisplayName: member.DisplayName})
			}
		}
	}
	writeJSON(w, http.StatusOK, map[string]any{"items": items, "lead": user.lead, "manage_accounts": user.manageAccounts, "members": members})
}

func fadaWorkBody(w http.ResponseWriter, r *http.Request, dest any) bool {
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 128<<10))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(dest); err != nil {
		fadaWorkError(w, http.StatusBadRequest, "invalid_input")
		return false
	}
	return true
}

func (h fadaWorkHandler) assign(w http.ResponseWriter, r *http.Request, user fadaWorkUser) {
	if !user.lead {
		fadaWorkError(w, http.StatusForbidden, "lead_required")
		return
	}
	var input fadaWorkItem
	if !fadaWorkBody(w, r, &input) {
		return
	}
	input.Subject, input.Brief = strings.TrimSpace(input.Subject), strings.TrimSpace(input.Brief)
	if input.Subject == "" || utf8.RuneCountInString(input.Subject) > 240 || input.Brief == "" ||
		input.Due.IsZero() || len(input.Brief) > 32000 || store.ValidateUserID(input.Assignee) != nil {
		fadaWorkError(w, http.StatusBadRequest, "invalid_assignment")
		return
	}
	item, err := readFadaWorkItem(h.db.QueryRowContext(r.Context(), `
        WITH item AS (
            INSERT INTO fada_work_items (tenant_id, subject, brief, assignee, created_by, due_at)
            SELECT $1, $2, $3, user_id, $5, $6 FROM tenant_users
            WHERE tenant_id = $1 AND user_id = $4 AND role IN ('member', 'operator')
            RETURNING *
        ), event AS (
            INSERT INTO fada_work_events (item_id, revision, action, actor)
            SELECT id, revision, 'assign', $5 FROM item
        ) SELECT `+fadaWorkColumns+` FROM item`,
		user.tenant, input.Subject, input.Brief, input.Assignee, user.id, input.Due))
	if errors.Is(err, sql.ErrNoRows) {
		fadaWorkError(w, http.StatusBadRequest, "invalid_assignee")
		return
	}
	if err != nil {
		fadaWorkError(w, http.StatusInternalServerError, "assignment_failed")
		return
	}
	writeJSON(w, http.StatusCreated, item)
}

func (h fadaWorkHandler) item(ctx context.Context, id string, user fadaWorkUser) (fadaWorkItem, error) {
	parsed, err := uuid.Parse(id)
	if err != nil {
		return fadaWorkItem{}, sql.ErrNoRows
	}
	return readFadaWorkItem(h.db.QueryRowContext(ctx, `SELECT `+fadaWorkColumns+`
        FROM fada_work_items WHERE id = $1 AND tenant_id = $2 AND ($3 OR assignee = $4)`,
		parsed, user.tenant, user.lead, user.id))
}

func (h fadaWorkHandler) detail(w http.ResponseWriter, r *http.Request, user fadaWorkUser) {
	item, err := h.item(r.Context(), r.PathValue("id"), user)
	if errors.Is(err, sql.ErrNoRows) {
		fadaWorkError(w, http.StatusNotFound, "task_not_found")
		return
	}
	if err != nil {
		fadaWorkError(w, http.StatusInternalServerError, "task_unavailable")
		return
	}
	rows, err := h.db.QueryContext(r.Context(), `SELECT revision, action, actor, content, created_at
        FROM fada_work_events WHERE item_id = $1 AND revision <= $2 ORDER BY revision DESC`, item.ID, item.Revision)
	if err != nil {
		fadaWorkError(w, http.StatusInternalServerError, "task_unavailable")
		return
	}
	defer rows.Close()
	events := []fadaWorkEvent{}
	for rows.Next() {
		var event fadaWorkEvent
		if err := rows.Scan(&event.Revision, &event.Action, &event.Actor, &event.Content, &event.At); err != nil {
			fadaWorkError(w, http.StatusInternalServerError, "task_unavailable")
			return
		}
		events = append(events, event)
	}
	if rows.Err() != nil {
		fadaWorkError(w, http.StatusInternalServerError, "task_unavailable")
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"item": item, "events": events})
}

type fadaTransition struct {
	from         string
	to           string
	lead         bool
	requiresText bool
}

var fadaWorkTransitions = map[string]fadaTransition{
	"accept":          {"assigned", "in_progress", false, false},
	"submit":          {"in_progress", "submitted", false, true},
	"request_changes": {"submitted", "changes_requested", true, true},
	"approve":         {"submitted", "approved", true, false},
}

func (h fadaWorkHandler) transition(w http.ResponseWriter, r *http.Request, user fadaWorkUser) {
	var input struct {
		Action   string `json:"action"`
		Revision int    `json:"revision"`
		Content  string `json:"content"`
	}
	if !fadaWorkBody(w, r, &input) {
		return
	}
	change, ok := fadaWorkTransitions[input.Action]
	input.Content = strings.TrimSpace(input.Content)
	id, idErr := uuid.Parse(r.PathValue("id"))
	if !ok || idErr != nil || input.Revision < 1 || len(input.Content) > 64000 ||
		(change.requiresText && input.Content == "") {
		fadaWorkError(w, http.StatusBadRequest, "invalid_transition")
		return
	}
	if change.lead && !user.lead {
		fadaWorkError(w, http.StatusForbidden, "lead_required")
		return
	}
	item, err := readFadaWorkItem(h.db.QueryRowContext(r.Context(), `
        WITH changed AS (
            UPDATE fada_work_items SET status = $1, revision = revision+1, updated_at = now()
            WHERE id = $2 AND tenant_id = $3 AND revision = $4 AND ($5 OR assignee = $6)
            AND (status = $7 OR ($8 = 'submit' AND status = 'changes_requested'))
            RETURNING *
        ), event AS (
            INSERT INTO fada_work_events (item_id, revision, action, actor, content)
            SELECT id, revision, $8, $6, $9 FROM changed
        ) SELECT `+fadaWorkColumns+` FROM changed`,
		change.to, id, user.tenant, input.Revision, change.lead, user.id, change.from, input.Action, input.Content))
	if errors.Is(err, sql.ErrNoRows) {
		fadaWorkError(w, http.StatusConflict, "task_changed_or_unavailable")
		return
	}
	if err != nil {
		fadaWorkError(w, http.StatusInternalServerError, "transition_failed")
		return
	}
	writeJSON(w, http.StatusOK, item)
}
