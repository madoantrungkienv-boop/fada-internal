package http

import (
	"bytes"
	"context"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/base64"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"sync"
	"time"
)

type fadaOpenRouterFlow struct {
	state, verifier string
	started         time.Time
}

var fadaOpenRouterPending = struct {
	sync.Mutex
	flows map[string]fadaOpenRouterFlow
}{flows: make(map[string]fadaOpenRouterFlow)}

const fadaOpenRouterTTL = 10 * time.Minute

var errFadaOpenRouterExchange = errors.New("OpenRouter did not return a connection")

func (h fadaWorkHandler) startOpenRouter(w http.ResponseWriter, r *http.Request, user fadaWorkUser) {
	if resolveAuth(r).PairedUserID != user.id {
		fadaWorkError(w, http.StatusForbidden, "browser_session_required")
		return
	}
	var seed [64]byte
	if _, err := rand.Read(seed[:]); err != nil {
		fadaWorkError(w, http.StatusServiceUnavailable, "authorization_unavailable")
		return
	}
	flow := fadaOpenRouterFlow{
		state: base64.RawURLEncoding.EncodeToString(seed[:32]), verifier: base64.RawURLEncoding.EncodeToString(seed[32:]), started: time.Now(),
	}
	actor := user.tenant.String() + "/" + user.id
	fadaOpenRouterPending.Lock()
	for key, item := range fadaOpenRouterPending.flows {
		if flow.started.Sub(item.started) >= fadaOpenRouterTTL {
			delete(fadaOpenRouterPending.flows, key)
		}
	}
	fadaOpenRouterPending.flows[actor] = flow
	fadaOpenRouterPending.Unlock()
	challenge := sha256.Sum256([]byte(flow.verifier))
	writeJSON(w, http.StatusOK, map[string]string{"state": flow.state, "challenge": base64.RawURLEncoding.EncodeToString(challenge[:])})
}

func (h fadaWorkHandler) exchangeOpenRouter(w http.ResponseWriter, r *http.Request, user fadaWorkUser) {
	if resolveAuth(r).PairedUserID != user.id {
		fadaWorkError(w, http.StatusForbidden, "browser_session_required")
		return
	}
	var input struct {
		State string `json:"state"`
		Code  string `json:"code"`
	}
	if !fadaWorkBody(w, r, &input) {
		return
	}
	if len(input.Code) == 0 || len(input.Code) > 512 {
		fadaWorkError(w, http.StatusBadRequest, "invalid_authorization")
		return
	}
	actor := user.tenant.String() + "/" + user.id
	fadaOpenRouterPending.Lock()
	flow, ok := fadaOpenRouterPending.flows[actor]
	valid := ok && time.Since(flow.started) < fadaOpenRouterTTL &&
		subtle.ConstantTimeCompare([]byte(flow.state), []byte(input.State)) == 1
	if valid {
		delete(fadaOpenRouterPending.flows, actor)
	}
	fadaOpenRouterPending.Unlock()
	if !valid {
		fadaWorkError(w, http.StatusBadRequest, "invalid_authorization")
		return
	}
	ctx, cancel := context.WithTimeout(user.runtimeContext(r.Context()), 15*time.Second)
	defer cancel()
	key, err := fadaExchangeOpenRouterCode(ctx, input.Code, flow.verifier)
	if err != nil {
		fadaWorkError(w, http.StatusBadGateway, "provider_authorization_failed")
		return
	}
	if !h.currentFadaActor(ctx, r, user) {
		fadaWorkError(w, http.StatusForbidden, "workspace_access_denied")
		return
	}
	if _, err := h.personal.personal.SetFadaPersonalProvider(ctx, "Model cá nhân", "openrouter", key, flow.started.UnixNano()); err != nil {
		fadaWorkError(w, http.StatusConflict, "preference_not_saved")
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"connected": true, "kind": "openrouter"})
}

func fadaExchangeOpenRouterCode(ctx context.Context, code, verifier string) (string, error) {
	payload, _ := json.Marshal(map[string]string{"code": code, "code_verifier": verifier, "code_challenge_method": "S256"})
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, "https://openrouter.ai/api/v1/auth/keys", bytes.NewReader(payload))
	if err != nil {
		return "", err
	}
	req.Header.Set("Content-Type", "application/json")
	resp, err := fadaModelHTTPClient().Do(req)
	if err != nil {
		return "", err
	}
	defer resp.Body.Close()
	var result struct {
		Key string `json:"key"`
	}
	if resp.StatusCode != http.StatusOK || json.NewDecoder(io.LimitReader(resp.Body, 8192)).Decode(&result) != nil || result.Key == "" {
		return "", errFadaOpenRouterExchange
	}
	return result.Key, nil
}
