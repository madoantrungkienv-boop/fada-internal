package agent

import (
	"context"
	"path/filepath"

	"github.com/nextlevelbuilder/goclaw/internal/bootstrap"
	"github.com/nextlevelbuilder/goclaw/internal/providerresolve"
	"github.com/nextlevelbuilder/goclaw/internal/providers"
	"github.com/nextlevelbuilder/goclaw/internal/store"
	"github.com/nextlevelbuilder/goclaw/internal/tools"
)

type fadaInactiveProvider struct{ model string }

func (p fadaInactiveProvider) Name() string         { return "fada-task-personal" }
func (p fadaInactiveProvider) DefaultModel() string { return p.model }
func (p fadaInactiveProvider) Chat(context.Context, providers.ChatRequest) (*providers.ChatResponse, error) {
	return nil, providerresolve.ErrFadaPersonalUnavailable
}
func (p fadaInactiveProvider) ChatStream(context.Context, providers.ChatRequest, func(providers.StreamChunk)) (*providers.ChatResponse, error) {
	return nil, providerresolve.ErrFadaPersonalUnavailable
}

func fadaPersonalLoop(ctx context.Context, deps ResolverDeps, ag *store.AgentData) *Loop {
	files := bootstrap.LoadFromStore(ctx, deps.AgentStore, ag.ID)
	if ag.AgentDescription != "" {
		files = append(files, bootstrap.ContextFile{Path: "AGENT_INSTRUCTIONS.md", Content: ag.AgentDescription})
	}
	workspace := filepath.Join(deps.Workspace, "fada-personal", ag.ID.String())
	return NewLoop(LoopConfig{
		ID: ag.AgentKey, AgentUUID: ag.ID, TenantID: ag.TenantID, DisplayName: ag.DisplayName,
		AgentType: ag.AgentType, ContextWindow: ag.ContextWindow, MaxTokens: ag.MaxTokens,
		Provider: fadaInactiveProvider{ag.Model}, Model: ag.Model, MaxIterations: 4, Sessions: deps.Sessions,
		ContextFiles: files, Tools: tools.NewRegistry(), MaxMessageChars: deps.MaxMessageChars,
		Workspace: workspace, DataDir: workspace, OnEvent: deps.OnEvent,
	})
}
