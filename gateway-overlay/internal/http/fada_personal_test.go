package http

import (
	"testing"
	"time"

	"github.com/google/uuid"
	"github.com/nextlevelbuilder/goclaw/internal/permissions"
	"github.com/nextlevelbuilder/goclaw/internal/store"
)

func TestFadaPersonalCapabilityRequiresScopedServerLease(t *testing.T) {
	now := time.Now()
	tenant := uuid.New()
	short := now.Add(time.Minute)
	long := now.Add(time.Hour)
	setup := func() authResult {
		return authResult{
			Authenticated: true, Role: permissions.RoleOperator, TenantID: tenant, TenantSlug: "fada",
			KeyData: &store.APIKeyData{TenantID: tenant, Name: "fada-company-runtime",
				OwnerID: "fada-aaaaaaaaaaaaaaaaaaaaaaaa", Scopes: []string{"operator.write"},
				CreatedBy: "system", ExpiresAt: &short},
		}
	}
	if !isFadaPersonalCapability(setup(), now) {
		t.Fatal("server lease was rejected")
	}
	for name, mutate := range map[string]func(*authResult){
		"gateway token": func(a *authResult) { a.KeyData = nil },
		"wrong tenant":  func(a *authResult) { a.KeyData.TenantID = uuid.New() },
		"wrong slug":    func(a *authResult) { a.TenantSlug = "master" },
		"unowned key":   func(a *authResult) { a.KeyData.OwnerID = "" },
		"admin scope":   func(a *authResult) { a.KeyData.Scopes = []string{"operator.admin"} },
		"direct issuer": func(a *authResult) { a.KeyData.CreatedBy = a.KeyData.OwnerID },
		"long lease":    func(a *authResult) { a.KeyData.ExpiresAt = &long },
		"revoked lease": func(a *authResult) { a.KeyData.Revoked = true },
	} {
		t.Run(name, func(t *testing.T) {
			actor := setup()
			mutate(&actor)
			if isFadaPersonalCapability(actor, now) {
				t.Fatal("invalid scope was accepted")
			}
		})
	}
}
