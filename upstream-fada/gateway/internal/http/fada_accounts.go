package http

import (
	"crypto/rand"
	"database/sql"
	"encoding/hex"
	"errors"
	"log/slog"
	"net/http"
	"regexp"
	"strings"
	"unicode/utf8"

	"github.com/nextlevelbuilder/goclaw/internal/store"
)

type fadaAccount struct {
	ID   string `json:"user_id"`
	Name string `json:"display_name"`
	Role string `json:"role"`
}

type fadaAccountPairing struct {
	UserID string `json:"user_id"`
	Code   string `json:"code"`
}

var fadaAccountID = regexp.MustCompile(`^fada-[0-9a-f]{24}$`)

func (h fadaWorkHandler) registerAccounts(mux *http.ServeMux, base string) {
	owner := func(next func(http.ResponseWriter, *http.Request, fadaWorkUser)) http.HandlerFunc {
		return h.protect(func(w http.ResponseWriter, r *http.Request, user fadaWorkUser) {
			if !user.manageAccounts {
				fadaWorkError(w, http.StatusForbidden, "account_owner_required")
				return
			}
			next(w, r, user)
		})
	}
	mux.HandleFunc("GET "+base+"/accounts", h.protect(h.accounts))
	mux.HandleFunc("DELETE "+base+"/accounts/{user}", h.protect(h.deleteAccount))
	mux.HandleFunc("POST "+base+"/accounts", owner(h.createAccount))
	mux.HandleFunc("PATCH "+base+"/accounts/{user}", owner(h.changeAccountRole))
	mux.HandleFunc("POST "+base+"/accounts/pairing", owner(h.approveAccountPairing))
}

func (h fadaWorkHandler) accounts(w http.ResponseWriter, r *http.Request, user fadaWorkUser) {
	if !user.lead {
		fadaWorkError(w, http.StatusForbidden, "account_lead_required")
		return
	}
	list, err := h.tenants.ListUsers(r.Context(), user.tenant)
	if err != nil {
		fadaWorkError(w, http.StatusInternalServerError, "accounts_unavailable")
		return
	}
	accounts := make([]fadaAccount, 0, len(list))
	accountIDs := make(map[string]bool, len(list))
	for _, account := range list {
		item := fadaAccount{ID: account.UserID, Role: account.Role}
		if account.DisplayName != nil {
			item.Name = *account.DisplayName
		}
		accounts = append(accounts, item)
		accountIDs[account.UserID] = true
	}
	pending := []string{}
	if user.manageAccounts && pkgPairingStore != nil {
		ctx := store.WithRole(user.runtimeContext(r.Context()), store.RoleOwner)
		for _, req := range pkgPairingStore.ListPending(ctx) {
			if accountIDs[req.AccountID] && req.Channel == "browser" && req.AccountID == req.Metadata["fada_user_id"] {
				pending = append(pending, req.AccountID)
			}
		}
	}
	writeJSON(w, http.StatusOK, map[string]any{"accounts": accounts, "pending": pending, "can_manage": user.manageAccounts})
}

func (h fadaWorkHandler) deleteAccount(w http.ResponseWriter, r *http.Request, user fadaWorkUser) {
	if !user.lead {
		fadaWorkError(w, http.StatusForbidden, "account_lead_required")
		return
	}
	target := r.PathValue("user")
	if target == user.id || !fadaAccountID.MatchString(target) {
		fadaWorkError(w, http.StatusBadRequest, "account_not_removable")
		return
	}
	ctx := r.Context()
	tx, err := h.db.BeginTx(ctx, nil)
	if err != nil {
		fadaWorkError(w, http.StatusServiceUnavailable, "account_not_removed")
		return
	}
	defer tx.Rollback()
	var removed string
	err = tx.QueryRowContext(ctx, `DELETE FROM tenant_users WHERE tenant_id=$1 AND user_id=$2
        AND role IN ('member','operator','viewer') RETURNING user_id`, user.tenant, target).Scan(&removed)
	if errors.Is(err, sql.ErrNoRows) {
		fadaWorkError(w, http.StatusNotFound, "account_not_removable")
		return
	}
	if err == nil {
		for _, query := range []string{
			`DELETE FROM paired_devices WHERE tenant_id=$1 AND channel='browser' AND metadata->>'fada_user_id'=$2`,
			`DELETE FROM pairing_requests WHERE tenant_id=$1 AND channel='browser' AND metadata->>'fada_user_id'=$2`,
			`UPDATE api_keys SET revoked=true, updated_at=now() WHERE tenant_id=$1 AND owner_id=$2 AND NOT revoked`,
		} {
			_, err = tx.ExecContext(ctx, query, user.tenant, removed)
			if err != nil {
				break
			}
		}
	}
	if err != nil || tx.Commit() != nil {
		fadaWorkError(w, http.StatusInternalServerError, "account_not_removed")
		return
	}
	pkgAPIKeyCache.invalidateAll()
	slog.Info("fada.account.removed", "actor", user.id, "account", removed)
	writeJSON(w, http.StatusOK, map[string]bool{"removed": true})
}

func fadaAssignableRole(role string) bool {
	return role == store.TenantRoleAdmin || role == store.TenantRoleMember
}

func (h fadaWorkHandler) createAccount(w http.ResponseWriter, r *http.Request, user fadaWorkUser) {
	var input fadaAccount
	if !fadaWorkBody(w, r, &input) {
		return
	}
	input.Name = strings.TrimSpace(input.Name)
	if input.ID != "" || input.Name == "" || utf8.RuneCountInString(input.Name) > 100 || !fadaAssignableRole(input.Role) {
		fadaWorkError(w, http.StatusBadRequest, "invalid_account")
		return
	}
	var id [12]byte
	if _, err := rand.Read(id[:]); err != nil {
		fadaWorkError(w, http.StatusInternalServerError, "account_not_created")
		return
	}
	input.ID = "fada-" + hex.EncodeToString(id[:])
	if _, err := h.tenants.CreateTenantUserReturning(r.Context(), user.tenant, input.ID, input.Name, input.Role); err != nil {
		fadaWorkError(w, http.StatusInternalServerError, "account_not_created")
		return
	}
	slog.Info("fada.account.created", "actor", user.id, "account", input.ID, "role", input.Role)
	writeJSON(w, http.StatusCreated, input)
}

func (h fadaWorkHandler) changeAccountRole(w http.ResponseWriter, r *http.Request, user fadaWorkUser) {
	var input struct {
		Role string `json:"role"`
	}
	if !fadaWorkBody(w, r, &input) {
		return
	}
	target := r.PathValue("user")
	if !fadaAccountID.MatchString(target) || target == user.id || !fadaAssignableRole(input.Role) {
		fadaWorkError(w, http.StatusBadRequest, "invalid_account_role")
		return
	}
	var updated string
	err := h.db.QueryRowContext(r.Context(), `UPDATE tenant_users SET role = $3, updated_at = now()
        WHERE tenant_id = $1 AND user_id = $2 AND role IN ('admin','member','operator','viewer')
        RETURNING user_id`, user.tenant, target, input.Role).Scan(&updated)
	if errors.Is(err, sql.ErrNoRows) {
		fadaWorkError(w, http.StatusNotFound, "account_not_editable")
		return
	}
	if err != nil {
		fadaWorkError(w, http.StatusInternalServerError, "role_not_updated")
		return
	}
	slog.Info("fada.account.role_changed", "actor", user.id, "account", updated, "role", input.Role)
	writeJSON(w, http.StatusOK, map[string]string{"user_id": updated, "role": input.Role})
}

func (h fadaWorkHandler) approveAccountPairing(w http.ResponseWriter, r *http.Request, user fadaWorkUser) {
	var input fadaAccountPairing
	if !fadaWorkBody(w, r, &input) {
		return
	}
	if pkgPairingStore == nil || !fadaAccountID.MatchString(input.UserID) || len(input.Code) != 8 {
		fadaWorkError(w, http.StatusBadRequest, "invalid_pairing_request")
		return
	}
	ctx := store.WithRole(user.runtimeContext(r.Context()), store.RoleOwner)
	targetRole, err := h.tenants.GetUserRole(ctx, user.tenant, input.UserID)
	if err != nil || (targetRole != store.TenantRoleAdmin && targetRole != store.TenantRoleMember && targetRole != store.TenantRoleOperator) {
		fadaWorkError(w, http.StatusNotFound, "account_not_editable")
		return
	}
	for _, req := range pkgPairingStore.ListPending(ctx) {
		if req.Code == input.Code && req.Channel == "browser" && req.AccountID == input.UserID &&
			req.Metadata["fada_user_id"] == input.UserID && strings.HasPrefix(req.SenderID, "fada-device-") {
			if _, err := pkgPairingStore.ApprovePairing(ctx, req.Code, user.id); err != nil {
				fadaWorkError(w, http.StatusConflict, "pairing_not_approved")
				return
			}
			slog.Info("fada.account.pairing_approved", "actor", user.id, "account", input.UserID)
			writeJSON(w, http.StatusOK, map[string]bool{"approved": true})
			return
		}
	}
	fadaWorkError(w, http.StatusNotFound, "pairing_not_pending")
}
