package store

import (
	"context"
	"os"

	"github.com/google/uuid"
)

func FadaBrowserPairingEnabled() bool {
	return os.Getenv("GOCLAW_FADA_PERSONAL_ENABLED") == "1"
}

type FadaBrowserIdentity struct {
	UserID   string
	TenantID uuid.UUID
	DeviceID string
}

type FadaBrowserPairingStore interface {
	StartFadaBrowserPairing(context.Context, string) (string, string, error)
	ResolveFadaBrowserPairing(context.Context, string) (FadaBrowserIdentity, error)
	FadaBrowserPairingStatus(context.Context, string) string
}
