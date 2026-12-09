package providerresolve

import (
	"context"
	"errors"
	"net/http"
	"testing"

	"github.com/google/uuid"
	"github.com/nextlevelbuilder/goclaw/internal/providers"
)

type fadaRevokedCredential struct{}

func (fadaRevokedCredential) LoadFadaPersonalCredential(context.Context, uuid.UUID, int64) (string, string, error) {
	return "", "", ErrFadaPersonalUnavailable
}

type fadaTripFunc func(*http.Request) (*http.Response, error)

func (f fadaTripFunc) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }

func TestFadaPersonalRevokedCredentialStopsBeforeDispatch(t *testing.T) {
	_, err := RunFadaPersonalChat(context.Background(), fadaRevokedCredential{}, func(context.Context) bool { return true }, uuid.New(), 1, "openai/gpt-4.1-mini",
		[]providers.Message{{Role: "user", Content: "test"}}, nil)
	if !errors.Is(err, ErrFadaPersonalUnavailable) {
		t.Fatalf("revoked credential returned %v", err)
	}
}

func TestFadaPersonalTransportRechecksEachDispatch(t *testing.T) {
	active := true
	var dispatched int
	transport := fadaRunTransport{
		recheck: func(context.Context) error {
			if !active {
				return ErrFadaPersonalUnavailable
			}
			return nil
		},
		next: fadaTripFunc(func(*http.Request) (*http.Response, error) {
			dispatched++
			return &http.Response{StatusCode: http.StatusOK, Body: http.NoBody}, nil
		}),
	}
	req, err := http.NewRequest("POST", "https://api.openai.com/v1/chat/completions", nil)
	if err != nil {
		t.Fatal(err)
	}
	response, err := transport.RoundTrip(req)
	if err != nil {
		t.Fatal(err)
	}
	response.Body.Close()
	active = false
	if _, err := transport.RoundTrip(req); !errors.Is(err, ErrFadaPersonalUnavailable) {
		t.Fatalf("retry returned %v", err)
	}
	if dispatched != 1 {
		t.Fatalf("dispatched %d times, want 1", dispatched)
	}
}
