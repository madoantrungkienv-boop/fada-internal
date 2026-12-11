package pg

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"strings"

	"github.com/google/uuid"
	"github.com/nextlevelbuilder/goclaw/internal/store"
)

const fadaDevicePrefix = "fada-device-"
const fadaAccountField = "fada_user_id"

var errFadaBrowser = errors.New("Fada browser pairing unavailable")

func FadaBrowserDeviceID(token string) (string, error) {
	raw, err := hex.DecodeString(token)
	if err != nil || len(raw) != 32 {
		return "", errFadaBrowser
	}
	hash := sha256.Sum256(raw)
	return fadaDevicePrefix + hex.EncodeToString(hash[:]), nil
}

func (s *PGPairingStore) StartFadaBrowserPairing(ctx context.Context, user string) (string, string, error) {
	if !fadaProviderOwner.MatchString(user) {
		return "", "", errFadaBrowser
	}
	var tenant uuid.UUID
	err := s.db.QueryRowContext(ctx, `SELECT t.id FROM tenants t
        JOIN tenant_users u ON t.id = u.tenant_id WHERE t.slug = 'fada' AND t.status = 'active'
        AND u.user_id = $1 AND u.role IN ('owner','admin','operator','member')`, user).Scan(&tenant)
	if err != nil {
		return "", "", errFadaBrowser
	}
	var random [32]byte
	if _, err := rand.Read(random[:]); err != nil {
		return "", "", errFadaBrowser
	}
	token := hex.EncodeToString(random[:])
	device, err := FadaBrowserDeviceID(token)
	if err != nil {
		return "", "", err
	}
	ctx = store.WithTenantID(ctx, tenant)
	code, err := s.RequestPairing(ctx, device, "browser", "", user, map[string]string{fadaAccountField: user})
	return code, token, err
}

func (s *PGPairingStore) ResolveFadaBrowserPairing(ctx context.Context, token string) (store.FadaBrowserIdentity, error) {
	var session store.FadaBrowserIdentity
	device, err := FadaBrowserDeviceID(token)
	if err != nil {
		return session, err
	}
	err = s.db.QueryRowContext(ctx, `SELECT d.tenant_id, u.user_id FROM paired_devices d
        JOIN tenants t ON t.id = d.tenant_id
        JOIN tenant_users u ON u.tenant_id = t.id AND u.user_id = d.metadata->>'fada_user_id'
        WHERE d.sender_id = $1 AND d.channel = 'browser' AND t.slug = 'fada' AND t.status = 'active'
        AND (d.expires_at IS NULL OR d.expires_at > now()) AND u.role IN ('owner','admin','operator','member')`,
		device).Scan(&session.TenantID, &session.UserID)
	if err != nil {
		return session, errFadaBrowser
	}
	session.DeviceID = device
	return session, nil
}

func (s *PGPairingStore) FadaBrowserPairingStatus(ctx context.Context, token string) string {
	if _, err := s.ResolveFadaBrowserPairing(ctx, token); err == nil {
		return "approved"
	}
	device, err := FadaBrowserDeviceID(token)
	if err != nil {
		return "expired"
	}
	var pending bool
	if err := s.db.QueryRowContext(ctx, `SELECT EXISTS (SELECT 1 FROM pairing_requests
        WHERE sender_id = $1 AND channel = 'browser' AND expires_at > now())`, device).Scan(&pending); err != nil || !pending {
		return "expired"
	}
	return "pending"
}

func isFadaBrowserDevice(id, channel string) bool {
	return channel == "browser" && strings.HasPrefix(id, fadaDevicePrefix)
}
