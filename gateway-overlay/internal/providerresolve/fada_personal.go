package providerresolve

import (
	"context"
	"errors"
	"net/http"
	"regexp"
	"sync/atomic"

	"github.com/google/uuid"
	"github.com/nextlevelbuilder/goclaw/internal/providers"
)

var ErrFadaPersonalUnavailable = errors.New("personal model is unavailable")
var fadaPersonalModel = regexp.MustCompile(`^[a-zA-Z0-9_.:-]+(?:/[a-zA-Z0-9_.:-]+)?$`)

type FadaCredentialStore interface {
	LoadFadaPersonalCredential(context.Context, uuid.UUID, int64) (string, string, error)
}

type fadaRunTransport struct {
	recheck func(context.Context) error
	next    http.RoundTripper
	sent    *atomic.Bool
}

func (t fadaRunTransport) RoundTrip(req *http.Request) (*http.Response, error) {
	if err := t.recheck(req.Context()); err != nil {
		return nil, err
	}
	if t.sent != nil && !t.sent.CompareAndSwap(false, true) {
		// A new Portal request is needed to recheck the task and authorize a retry.
		return nil, ErrFadaPersonalUnavailable
	}
	return t.next.RoundTrip(req)
}

// RunFadaPersonalChat is an explicit inference entry point. It never runs tools,
// consults the company registry or the agent's model fallback. The caller must
// use authenticated actor context and validate the task again before storing output.
func RunFadaPersonalChat(ctx context.Context, credentials FadaCredentialStore, authorize func(context.Context) bool, id uuid.UUID, generation int64, model string, messages []providers.Message, tools []providers.ToolDefinition) (*providers.ChatResponse, error) {
	if credentials == nil || authorize == nil || !authorize(ctx) || id == uuid.Nil || generation <= 0 || len(model) > 128 ||
		!fadaPersonalModel.MatchString(model) || len(messages) == 0 {
		return nil, ErrFadaPersonalUnavailable
	}
	base, key, err := credentials.LoadFadaPersonalCredential(ctx, id, generation)
	if err != nil || key == "" || (base != "https://api.openai.com/v1" && base != "https://openrouter.ai/api/v1") {
		return nil, ErrFadaPersonalUnavailable
	}
	recheck := func(ctx context.Context) error {
		if !authorize(ctx) {
			return ErrFadaPersonalUnavailable
		}
		currentBase, currentKey, err := credentials.LoadFadaPersonalCredential(ctx, id, generation)
		if err != nil || currentBase != base || currentKey != key {
			return ErrFadaPersonalUnavailable
		}
		return nil
	}
	client := providers.NewDefaultHTTPClient()
	transport := client.Transport
	if transport == nil {
		transport = http.DefaultTransport
	}
	client.Transport = fadaRunTransport{recheck: recheck, next: transport, sent: &atomic.Bool{}}
	client.CheckRedirect = func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }
	provider := providers.NewOpenAIProvider("fada-personal", key, base, model).WithHTTPClient(client)
	response, err := provider.Chat(ctx, providers.ChatRequest{Model: model, Messages: messages, Tools: tools})
	if err != nil || response == nil || recheck(ctx) != nil {
		// Upstream errors can include headers, account details, or echoed content.
		return nil, ErrFadaPersonalUnavailable
	}
	return response, nil
}
