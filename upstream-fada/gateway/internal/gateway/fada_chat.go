package gateway

import (
	"context"

	"github.com/google/uuid"
	"github.com/nextlevelbuilder/goclaw/internal/providerresolve"
	"github.com/nextlevelbuilder/goclaw/internal/providers"
	"github.com/nextlevelbuilder/goclaw/internal/store"
)

func (s *Server) UsesFadaBrowserSession(client *Client) bool {
	return client.fadaPairingToken != ""
}

func (s *Server) ResolveFadaBrowserChat(ctx context.Context, client *Client, agentID uuid.UUID) (providers.Provider, string, error) {
	if s.fadaPersonalHandler == nil || !s.UsesFadaBrowserSession(client) ||
		!s.router.checkFadaBrowser(ctx, client) {
		return nil, "", providerresolve.ErrFadaPersonalUnavailable
	}
	pairing, ok := s.pairingService.(store.FadaBrowserPairingStore)
	if !ok {
		return nil, "", providerresolve.ErrFadaPersonalUnavailable
	}
	tenant, user, token := client.tenantID, client.userID, client.fadaPairingToken
	ctx = store.WithUserID(store.WithTenantID(ctx, tenant), user)
	return s.fadaPersonalHandler.ResolveBrowserChat(ctx, agentID, func(ctx context.Context) bool {
		identity, err := pairing.ResolveFadaBrowserPairing(ctx, token)
		return err == nil && identity.TenantID == tenant && identity.UserID == user
	})
}
