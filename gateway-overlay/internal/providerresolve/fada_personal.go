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
var fadaPersonalModel = regexp.MustCompile(`^[a-zA-Z0-9_.:-]+(?:/[a-zA-Z0-9_.:-]+)*$`)

type FadaCredentialStore interface {
	LoadFadaPersonalCredential(context.Context, uuid.UUID, int64) (string, string, error)
}

type fadaRunTransport struct {
	recheck   func(context.Context) error
	next      http.RoundTripper
	sent      *atomic.Bool
	ollamaKey string
}

func (t fadaRunTransport) RoundTrip(req *http.Request) (*http.Response, error) {
	if err := t.recheck(req.Context()); err != nil {
		return nil, err
	}
	if t.sent != nil && !t.sent.CompareAndSwap(false, true) {
		// A new Portal request is needed to recheck the task and authorize a retry.
		return nil, ErrFadaPersonalUnavailable
	}
	if t.ollamaKey != "" {
		if req.URL.Scheme != "https" || req.URL.Host != "ollama.com" {
			return nil, ErrFadaPersonalUnavailable
		}
		req = req.Clone(req.Context())
		req.Header.Set("Authorization", "Bearer "+t.ollamaKey)
	}
	return t.next.RoundTrip(req)
}

// RunFadaPersonalChat is an explicit inference entry point. It never runs tools,
// consults the company registry or the agent's model fallback. The caller must
// use authenticated actor context and validate the task again before storing output.
func RunFadaPersonalChat(ctx context.Context, credentials FadaCredentialStore, authorize func(context.Context) bool, id uuid.UUID, generation int64, model string, messages []providers.Message, tools []providers.ToolDefinition) (*providers.ChatResponse, error) {
	if len(messages) == 0 {
		return nil, ErrFadaPersonalUnavailable
	}
	provider, recheck, err := NewFadaPersonalProvider(ctx, credentials, authorize, id, generation, model, true)
	if err != nil {
		return nil, err
	}
	response, err := provider.Chat(ctx, providers.ChatRequest{Model: model, Messages: messages, Tools: tools})
	if err != nil || response == nil || recheck(ctx) != nil {
		return nil, ErrFadaPersonalUnavailable
	}
	return response, nil
}

// NewFadaPersonalProvider returns an uncached credential bound to the authenticated actor.
// A task loop checks the live grant and credential before each HTTP call.
func NewFadaPersonalProvider(ctx context.Context, credentials FadaCredentialStore, authorize func(context.Context) bool, id uuid.UUID, generation int64, model string, singleRequest bool) (providers.Provider, func(context.Context) error, error) {
	if credentials == nil || authorize == nil || !authorize(ctx) || id == uuid.Nil || generation <= 0 || len(model) > 128 || !fadaPersonalModel.MatchString(model) {
		return nil, nil, ErrFadaPersonalUnavailable
	}
	base, key, err := credentials.LoadFadaPersonalCredential(ctx, id, generation)
	if err != nil || key == "" {
		return nil, nil, ErrFadaPersonalUnavailable
	}
	var kind string
	for _, preset := range providers.FadaProviderPresets() {
		if preset.Base == base {
			kind = preset.Kind
			break
		}
	}
	if kind == "" {
		return nil, nil, ErrFadaPersonalUnavailable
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
	guarded := fadaRunTransport{recheck: recheck, next: transport}
	if singleRequest {
		guarded.sent = &atomic.Bool{}
	}
	if kind == "ollama_cloud" {
		guarded.ollamaKey = key
	}
	client.Transport = guarded
	client.CheckRedirect = func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }
	if kind == "ollama_cloud" {
		numCtx := providers.OllamaDefaultNumCtx
		return providers.NewOllamaProvider(kind, base, model, &numCtx, client), recheck, nil
	}
	if kind == "anthropic_native" {
		provider := providers.NewAnthropicProvider(key, providers.WithAnthropicBaseURL(base),
			providers.WithAnthropicModel(model), providers.WithAnthropicHTTPClient(client))
		return provider, recheck, nil
	}
	provider := providers.NewOpenAIProvider(kind, key, base, model).WithHTTPClient(client).WithProviderType(kind)
	return provider, recheck, nil
}
