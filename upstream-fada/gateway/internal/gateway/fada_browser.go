package gateway

import (
	"context"

	"github.com/nextlevelbuilder/goclaw/internal/permissions"
	"github.com/nextlevelbuilder/goclaw/internal/store"
	"github.com/nextlevelbuilder/goclaw/pkg/protocol"
)

func (r *MethodRouter) connectFadaBrowser(ctx context.Context, client *Client, req *protocol.RequestFrame, user, token string) {
	pairing, ok := r.server.pairingService.(store.FadaBrowserPairingStore)
	if !ok {
		client.SendResponse(protocol.NewErrorResponse(req.ID, protocol.ErrUnauthorized, "Fada pairing unavailable"))
		return
	}
	if token != "" {
		identity, err := pairing.ResolveFadaBrowserPairing(ctx, token)
		if err != nil || (user != "" && user != identity.UserID) {
			client.SendResponse(protocol.NewErrorResponse(req.ID, protocol.ErrUnauthorized, "Fada pairing unavailable"))
			return
		}
		client.authenticated = true
		client.userID = identity.UserID
		client.role = permissions.RoleOperator
		client.tenantID = identity.TenantID
		client.pairedSenderID = identity.DeviceID
		client.pairedChannel = "browser"
		client.fadaPairingToken = token
		r.sendConnectResponse(ctx, client, req.ID)
		return
	}
	code, secret, err := pairing.StartFadaBrowserPairing(ctx, user)
	if err != nil {
		client.SendResponse(protocol.NewErrorResponse(req.ID, protocol.ErrUnauthorized, "Fada pairing unavailable"))
		return
	}
	client.pairingCode = code
	client.pairingPending = true
	client.SendResponse(protocol.NewOKResponse(req.ID, map[string]any{
		"protocol": protocol.ProtocolVersion, "status": "pending_pairing",
		"pairing_code": code, "sender_id": secret,
	}))
}

func (r *MethodRouter) checkFadaBrowser(ctx context.Context, client *Client) bool {
	if client.fadaPairingToken == "" {
		return true
	}
	pairing, ok := r.server.pairingService.(store.FadaBrowserPairingStore)
	if !ok {
		return false
	}
	identity, err := pairing.ResolveFadaBrowserPairing(ctx, client.fadaPairingToken)
	return err == nil && identity.UserID == client.userID && identity.TenantID == client.tenantID
}
