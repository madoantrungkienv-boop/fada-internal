package http

import (
	"crypto/rand"
	"database/sql"
	"encoding/hex"
	"encoding/json"
	"errors"
	"log/slog"
	"net/http"
	"regexp"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/google/uuid"
	"github.com/nextlevelbuilder/goclaw/internal/store/pg"
	"golang.org/x/crypto/bcrypt"
	"golang.org/x/time/rate"
)

var fadaUsername = regexp.MustCompile(`^[a-z0-9][a-z0-9_.-]{2,79}$`)
var fadaPasswordThrottle = rate.NewLimiter(4, 12)
var fadaDummyHash, _ = bcrypt.GenerateFromPassword([]byte("fada-unused-dummy-credential"), bcrypt.DefaultCost)

func (h fadaWorkHandler) registerProfile(mux *http.ServeMux, base string) {
	mux.HandleFunc("GET "+base+"/profile", h.protect(h.profile))
	mux.HandleFunc("PATCH "+base+"/profile", h.protect(h.updateProfile))
	mux.HandleFunc("POST "+base+"/password/session", h.passwordSession)
}

func (h fadaWorkHandler) profile(w http.ResponseWriter, r *http.Request, user fadaWorkUser) {
	var name, username string
	var password bool
	err := h.db.QueryRowContext(r.Context(), `
        SELECT coalesce(u.display_name,''), coalesce(a.username,''), coalesce(a.password_hash,'') <> ''
        FROM tenant_users u LEFT JOIN fada_account_logins a USING (tenant_id,user_id)
        WHERE u.tenant_id=$1 AND u.user_id=$2`, user.tenant, user.id).Scan(&name, &username, &password)
	if err != nil {
		fadaWorkError(w, http.StatusNotFound, "profile_unavailable")
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"user_id": user.id, "display_name": name, "username": username, "has_password": password})
}

func (h fadaWorkHandler) updateProfile(w http.ResponseWriter, r *http.Request, user fadaWorkUser) {
	device, err := pg.FadaBrowserDeviceID(r.Header.Get("X-GoClaw-Sender-Id"))
	if err != nil || resolveAuth(r).PairedUserID != user.id {
		fadaWorkError(w, http.StatusForbidden, "browser_session_required")
		return
	}
	var input struct {
		Name     string `json:"display_name"`
		Username string `json:"username"`
		Current  string `json:"current_password"`
		Password string `json:"new_password"`
	}
	if !fadaWorkBody(w, r, &input) {
		return
	}
	input.Name = strings.TrimSpace(input.Name)
	input.Username = strings.ToLower(strings.TrimSpace(input.Username))
	if input.Name == "" || utf8.RuneCountInString(input.Name) > 100 ||
		(input.Username != "" && !fadaUsername.MatchString(input.Username)) ||
		(input.Password != "" && (len(input.Password) > 72 || utf8.RuneCountInString(input.Password) < 12 || strings.TrimSpace(input.Password) == "")) ||
		len(input.Current) > 72 {
		fadaWorkError(w, http.StatusBadRequest, "invalid_profile")
		return
	}
	ctx := r.Context()
	tx, err := h.db.BeginTx(ctx, nil)
	if err != nil {
		fadaWorkError(w, http.StatusServiceUnavailable, "profile_unavailable")
		return
	}
	defer tx.Rollback()

	var username, hash string
	err = tx.QueryRowContext(ctx, `SELECT coalesce(a.username,''),coalesce(a.password_hash,'')
        FROM tenant_users u LEFT JOIN fada_account_logins a USING (tenant_id,user_id)
        WHERE u.tenant_id=$1 AND u.user_id=$2 AND u.role IN ('owner','admin','operator','member')
        FOR UPDATE OF u`, user.tenant, user.id).Scan(&username, &hash)
	if err != nil {
		fadaWorkError(w, http.StatusForbidden, "profile_unavailable")
		return
	}
	nextUsername := input.Username
	if nextUsername == "" {
		nextUsername = username
	}
	if nextUsername != username || input.Password != "" {
		if hash != "" && bcrypt.CompareHashAndPassword([]byte(hash), []byte(input.Current)) != nil {
			fadaWorkError(w, http.StatusForbidden, "current_password_invalid")
			return
		}
		if nextUsername == "" {
			fadaWorkError(w, http.StatusBadRequest, "username_required")
			return
		}
		if input.Password != "" {
			sealed, err := bcrypt.GenerateFromPassword([]byte(input.Password), bcrypt.DefaultCost)
			if err != nil {
				fadaWorkError(w, http.StatusInternalServerError, "profile_unavailable")
				return
			}
			hash = string(sealed)
		}
		_, err = tx.ExecContext(ctx, `INSERT INTO fada_account_logins (tenant_id,user_id,username,password_hash)
            VALUES ($1,$2,$3,$4) ON CONFLICT (tenant_id,user_id) DO UPDATE
            SET username=EXCLUDED.username,password_hash=EXCLUDED.password_hash,failed_attempts=0,locked_until=NULL`,
			user.tenant, user.id, nextUsername, hash)
		var conflict interface{ SQLState() string }
		if errors.As(err, &conflict) && conflict.SQLState() == "23505" {
			fadaWorkError(w, http.StatusConflict, "username_in_use")
			return
		}
		if err == nil {
			_, err = tx.ExecContext(ctx, `DELETE FROM paired_devices WHERE tenant_id=$1 AND channel='browser'
                AND metadata->>'fada_user_id'=$2 AND metadata->>'fada_login'='password' AND sender_id<>$3`, user.tenant, user.id, device)
		}
		if err != nil {
			fadaWorkError(w, http.StatusInternalServerError, "profile_unavailable")
			return
		}
	}
	if _, err = tx.ExecContext(ctx, `UPDATE tenant_users SET display_name=$3, updated_at=now() WHERE tenant_id=$1 AND user_id=$2`,
		user.tenant, user.id, input.Name); err != nil || tx.Commit() != nil {
		fadaWorkError(w, http.StatusInternalServerError, "profile_unavailable")
		return
	}
	slog.Info("fada.account.profile_updated", "actor", user.id)
	writeJSON(w, http.StatusOK, map[string]any{"user_id": user.id, "display_name": input.Name, "username": nextUsername, "has_password": hash != ""})
}

func (h fadaWorkHandler) passwordSession(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	if !fadaPasswordThrottle.Allow() {
		fadaWorkError(w, http.StatusTooManyRequests, "try_again_later")
		return
	}
	var input struct {
		Username string `json:"username"`
		Password string `json:"password"`
	}
	if !fadaWorkBody(w, r, &input) {
		return
	}
	input.Username = strings.ToLower(strings.TrimSpace(input.Username))
	if !fadaUsername.MatchString(input.Username) || len(input.Password) > 72 {
		fadaWorkError(w, http.StatusUnauthorized, "invalid_login")
		return
	}
	ctx := r.Context()
	tx, err := h.db.BeginTx(ctx, nil)
	if err != nil {
		fadaWorkError(w, http.StatusServiceUnavailable, "login_unavailable")
		return
	}
	defer tx.Rollback()
	var tenant uuid.UUID
	var user, hash string
	var attempts int
	var locked sql.NullTime
	err = tx.QueryRowContext(ctx, `SELECT a.tenant_id,a.user_id
        FROM fada_account_logins a JOIN tenant_users u USING (tenant_id,user_id) JOIN tenants t ON t.id=a.tenant_id
        WHERE t.slug='fada' AND t.status='active' AND u.role IN ('owner','admin','operator','member')
        AND a.username=$1 FOR UPDATE OF u`, input.Username).Scan(&tenant, &user)
	if err == nil {
		err = tx.QueryRowContext(ctx, `SELECT password_hash,failed_attempts,locked_until FROM fada_account_logins
            WHERE tenant_id=$1 AND user_id=$2 AND username=$3`, tenant, user, input.Username).Scan(&hash, &attempts, &locked)
	}
	if err != nil || hash == "" {
		_ = bcrypt.CompareHashAndPassword(fadaDummyHash, []byte(input.Password))
		fadaWorkError(w, http.StatusUnauthorized, "invalid_login")
		return
	}
	if locked.Valid && locked.Time.After(time.Now()) {
		_ = bcrypt.CompareHashAndPassword(fadaDummyHash, []byte(input.Password))
		fadaWorkError(w, http.StatusUnauthorized, "invalid_login")
		return
	}
	if locked.Valid {
		attempts = 0
	}
	if bcrypt.CompareHashAndPassword([]byte(hash), []byte(input.Password)) != nil {
		if _, err := tx.ExecContext(ctx, `UPDATE fada_account_logins SET failed_attempts=$3,
            locked_until=CASE WHEN $3 >= 5 THEN now()+interval '15 minutes' ELSE NULL END
            WHERE tenant_id=$1 AND user_id=$2`, tenant, user, attempts+1); err == nil {
			_ = tx.Commit()
		}
		fadaWorkError(w, http.StatusUnauthorized, "invalid_login")
		return
	}
	var random [32]byte
	if _, err := rand.Read(random[:]); err != nil {
		fadaWorkError(w, http.StatusServiceUnavailable, "login_unavailable")
		return
	}
	token := hex.EncodeToString(random[:])
	device, err := pg.FadaBrowserDeviceID(token)
	if err != nil {
		fadaWorkError(w, http.StatusServiceUnavailable, "login_unavailable")
		return
	}
	metadata, _ := json.Marshal(map[string]string{"fada_user_id": user, "fada_login": "password"})
	if _, err := tx.ExecContext(ctx, `DELETE FROM paired_devices WHERE tenant_id=$1 AND channel='browser'
        AND metadata->>'fada_user_id'=$2 AND metadata->>'fada_login'='password' AND expires_at<=now()`, tenant, user); err != nil {
		fadaWorkError(w, http.StatusServiceUnavailable, "login_unavailable")
		return
	}
	if _, err = tx.ExecContext(ctx, `INSERT INTO paired_devices
         (id,sender_id,channel,chat_id,paired_by,paired_at,metadata,expires_at,tenant_id)
         VALUES ($1,$2,'browser','','fada-password',now(),$3,now()+interval '12 hours',$4)`,
		uuid.New(), device, metadata, tenant); err == nil {
		_, err = tx.ExecContext(ctx, `UPDATE fada_account_logins SET failed_attempts=0,locked_until=NULL
            WHERE tenant_id=$1 AND user_id=$2`, tenant, user)
	}
	if err != nil || tx.Commit() != nil {
		fadaWorkError(w, http.StatusServiceUnavailable, "login_unavailable")
		return
	}
	writeJSON(w, http.StatusOK, map[string]string{"user_id": user, "sender_id": token})
}
