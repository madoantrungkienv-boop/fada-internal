"""Add the Fada work board to the pinned GoClaw source export."""

import argparse
import runpy
from pathlib import Path
from shutil import copyfile


def replace(path: Path, anchor: str, replacement: str) -> None:
    content = path.read_bytes()
    newline = "\r\n" if b"\r\n" in content else "\n"
    marker = anchor.replace("\n", newline).encode("utf-8")
    if content.count(marker) != 1:
        raise ValueError(f"GoClaw source differs at {path}")
    path.write_bytes(content.replace(marker, replacement.replace("\n", newline).encode("utf-8"), 1))


def insert(path: Path, anchor: str, addition: str) -> None:
    replace(path, anchor, addition + anchor)


def wire_pairing(gateway: Path) -> None:
    router = gateway / "internal/gateway/router.go"
    insert(router, "\t// Permission check:", """	if req.Method != protocol.MethodConnect && !r.checkFadaBrowser(ctx, client) {
        client.SendResponse(protocol.NewErrorResponse(req.ID, protocol.ErrTenantAccessRevoked, "pairing revoked"))
        return
    }

""")
    insert(router, "\t// Path 3: Token configured", """	if store.FadaBrowserPairingEnabled() {
        if params.Token != "" {
            client.SendResponse(protocol.NewErrorResponse(req.ID, protocol.ErrUnauthorized, "Fada pairing unavailable"))
            return
        }
        r.connectFadaBrowser(ctx, client, req, params.UserID, params.SenderID)
        return
    }

""")
    insert(gateway / "internal/gateway/client.go", "\tpairedSenderID string", "\tfadaPairingToken string\n")

    auth = gateway / "internal/http/auth.go"
    replace(auth, "type authResult struct {\n", "type authResult struct {\n\tPairedUserID string\n")
    insert(auth, "\t// Browser pairing → role derived", """	if store.FadaBrowserPairingEnabled() && r.Header.Get("X-GoClaw-Sender-Id") != "" {
        pairing, ok := pkgPairingStore.(store.FadaBrowserPairingStore)
        if !ok || bearer != "" {
            return authResult{}
        }
        identity, err := pairing.ResolveFadaBrowserPairing(r.Context(), r.Header.Get("X-GoClaw-Sender-Id"))
        if err != nil {
            return authResult{}
        }
        return authResult{Role: permissions.RoleOperator, Authenticated: true, TenantID: identity.TenantID,
            TenantSlug: "fada", PairedUserID: identity.UserID}
    }
""")
    insert(auth, "\t// If the API key has a bound owner", """	if auth.PairedUserID != "" {
        userID = auth.PairedUserID
    }
""")

    methods = gateway / "internal/gateway/methods/pairing.go"
    insert(methods, '\tpaired, pairErr := m.service.IsPaired(ctx, params.SenderID, "browser")', """	if store.FadaBrowserPairingEnabled() {
        status := "expired"
        if pairing, ok := m.service.(store.FadaBrowserPairingStore); ok {
            status = pairing.FadaBrowserPairingStatus(ctx, params.SenderID)
        }
        client.SendResponse(protocol.NewOKResponse(req.ID, map[string]any{"status": status}))
        return
    }
""")
    # The approval code is an Owner action; lower roles cannot exercise it
    # from another GoClaw pairing entry point.
    pg = gateway / "internal/store/pg/pairing.go"
    insert(pg, "\t// Remove from pending", """	if isFadaBrowserDevice(senderID, channel) && !store.IsOwnerRole(ctx) {
        return nil, errFadaBrowser
    }

""")
    replace(
        pg,
        'WHERE code = $1", code)',
        '''WHERE code = $1 AND ($2 OR NOT (channel = 'browser' AND left(sender_id, 12) = 'fada-device-'))", code, store.IsOwnerRole(ctx))''',
    )
    for method in ("RevokePairing", "SetPairingPermanent"):
        start = pg.read_text(encoding="utf-8").index(f"func (s *PGPairingStore) {method}(")
        signature = pg.read_text(encoding="utf-8")[start:].splitlines()[0]
        replace(pg, signature, signature + """
    if isFadaBrowserDevice(senderID, channel) && !store.IsOwnerRole(ctx) {
        return errFadaBrowser
    }
""")
    for table in ("pairing_requests", "paired_devices"):
        anchor = f"FROM {table} WHERE tenant_id = $1 ORDER BY"
        replace(pg, anchor, f"FROM {table} WHERE tenant_id = $1 AND ($2 OR NOT (channel = 'browser' AND left(sender_id, 12) = 'fada-device-')) ORDER BY")
    replace(pg, "ORDER BY created_at DESC`, tid)", "ORDER BY created_at DESC`, tid, store.IsOwnerRole(ctx))")
    replace(pg, "ORDER BY paired_at DESC`, tid)", "ORDER BY paired_at DESC`, tid, store.IsOwnerRole(ctx))")



def wire_resource_creation(gateway: Path, web: Path) -> None:
    agents = gateway / "internal/http/agents.go"
    replace(
        agents,
        'mux.HandleFunc("POST /v1/agents", h.adminMiddleware(h.handleCreate))',
        'mux.HandleFunc("POST /v1/agents", fadaMemberCreate(h.adminMiddleware(h.handleCreate), h.handleCreate))',
    )
    insert(agents, "	req := createReq.AgentData", """	if private, _ := r.Context().Value(fadaMemberCreateKey{}).(bool); private {
        original := createReq.AgentData
        createReq.AgentData = store.AgentData{
            AgentKey: original.AgentKey, DisplayName: original.DisplayName,
            AgentDescription: original.AgentDescription, Emoji: original.Emoji,
            AgentType: store.AgentTypePredefined, Provider: "fada-task-personal", Model: original.Model,
        }
        noSummon := false
        createReq.Summon = &noSummon
        createReq.GrantGatewayOperatorAccess = false
    }
""")
    skills = gateway / "internal/http/skills.go"
    replace(
        skills,
        'mux.HandleFunc("POST /v1/skills/upload", h.adminMiddleware(h.handleUpload))',
        'mux.HandleFunc("POST /v1/skills/upload", fadaMemberCreate(h.adminMiddleware(h.handleUpload), h.handleUpload))',
    )
    upload = gateway / "internal/http/skills_upload.go"
    insert(upload, "	// Save to temp file for zip processing", """	memberCreate, _ := r.Context().Value(fadaMemberCreateKey{}).(bool)
    if memberCreate && len(managerAgentIDs) != 0 {
        fadaWorkError(w, http.StatusForbidden, "skill_manager_admin_required")
        return
    }

""")
    insert(upload, "	// Check slug conflict with system skill", """	if memberCreate {
        if len(slug) > 180 {
            fadaWorkError(w, http.StatusBadRequest, "skill_slug_too_long")
            return
        }
        ownerHash := sha256.Sum256([]byte(userID))
        slug = fmt.Sprintf("fada-skill-%x-%s", ownerHash[:16], slug)
        r = r.WithContext(context.WithValue(r.Context(), fadaPrivateSkillKey{}, true))
    }

""")
    runtime = gateway / "internal/http/fada_work.go"
    insert(runtime, '	if body.Skill != "" {', """	if ag.Provider == "fada-task-personal" && strings.TrimSpace(ag.AgentDescription) != "" {
        files = append(files, bootstrap.ContextFile{Path: "AGENT_INSTRUCTIONS.md", Content: ag.AgentDescription})
    }
""")
    dialog = web / "pages/agents/agent-create-dialog.tsx"
    with_auth = 'import { useAuthStore } from "@/stores/use-auth-store";\n'
    with_auth += 'import { useFadaModelStatus } from "@/pages/fada-work/personal-model-form";\n'
    file_content = dialog.read_text(encoding="utf8")
    dialog.write_text(with_auth + file_content, encoding="utf8")
    insert(dialog, '  const provider = watch("provider");', """  const personal = useAuthStore(state => state.tenantSlug === "fada" && state.role === "operator");
  const personalModel = useFadaModelStatus(open && personal && !initialModel);
  useEffect(() => {
    if (open && personal) setValue("provider", "fada-task-personal", { shouldValidate: true });
  }, [open, personal, setValue]);

""")
    insert(dialog, "  open: boolean;", "  initialModel?: string;\n")
    replace(dialog, "{ open, onOpenChange, onCreate }: AgentCreateDialogProps",
            "{ open, onOpenChange, onCreate, initialModel }: AgentCreateDialogProps")
    replace(dialog, '      model: "",', '      model: initialModel ?? "",')
    insert(dialog, '  const agentKey = watch("agentKey");', """  useEffect(() => {
    const suggested = initialModel || personalModel?.model;
    if (open && personal && suggested && !model) setValue("model", suggested, { shouldValidate: true });
  }, [open, personal, initialModel, personalModel?.model, model, setValue]);
""")
    insert(dialog, "            enabledProviders={enabledProviders}", "            personal={personal}\n")
    fields = web / "pages/agents/agent-identity-and-model-fields.tsx"
    insert(fields, "  enabledProviders: ProviderData[];", "  personal?: boolean;\n")
    insert(fields, "  enabledProviders,", "  personal,\n")
    replace(fields, "{enabledProviders.length > 0 ? (",
            '{personal ? <p className="text-sm">AI cá nhân của tài khoản</p> : enabledProviders.length > 0 ? (')
    replace(fields, '{!verifyResult && provider && !modelsLoading && models.length === 0 && (',
            '{!personal && !verifyResult && provider && !modelsLoading && models.length === 0 && (')
    replace(fields, "disabled={!provider || !model.trim() || verifying}",
            "disabled={personal || !provider || !model.trim() || verifying}")

def prepare(archive: Path, destination: Path) -> None:
    shared_overlay = Path(__file__).resolve().parent.parent / "gateway-overlay/prepare.py"
    gateway = runpy.run_path(str(shared_overlay))["prepare"](archive, destination)
    extension = Path(__file__).with_name("gateway")
    for path in extension.rglob("*"):
        if path.is_file():
            target = gateway / path.relative_to(extension)
            if target.exists():
                raise ValueError(f"GoClaw source already contains {target}")
            copyfile(path, target)
    replace(
        gateway / "internal/upgrade/version.go",
        "const RequiredSchemaVersion uint = 101",
        "const RequiredSchemaVersion uint = 102",
    )
    server = gateway / "internal/gateway/server.go"
    insert(
        server,
        '\t// WebSocket endpoint',
        '\thttpapi.RegisterFadaWork(mux, s.sqlDB, s.tenantStore, s.apiKeyStore, s.fadaPersonalHandler)\n\n',
    )
    insert(
        server,
        '\tapiKeyStore ',
        '\tfadaPersonalHandler *httpapi.FadaPersonalHandler\n',
    )
    insert(
        server,
        '\ts.handlers = append(s.handlers, h)\n}\n\n// SetRuntimeLogsHandler',
        '\ts.fadaPersonalHandler = h\n',
    )
    wire_pairing(gateway)
    insert(gateway / "internal/agent/resolver.go", "\t\t// Resolve provider (tenant-aware:",
           '\t\tif ag.Provider == "fada-task-personal" {\n'
           '\t\t\treturn fadaPersonalLoop(ctx, deps, ag), nil\n\t\t}\n\n')
    chat = gateway / "internal/gateway/methods/chat.go"
    replace(chat, "type ChatMethods struct {", "type ChatMethods struct {\n\tfadaServer *gateway.Server")
    insert(chat, "func (m *ChatMethods) SetAudioManager", "func (m *ChatMethods) SetFadaServer(server *gateway.Server) { m.fadaServer = server }\n\n")
    insert(chat, "\tloop := primary.loop", """	var personalProvider providers.Provider
	var personalModel string
	if m.fadaServer != nil && m.fadaServer.UsesFadaBrowserSession(primary.client) {
		var err error
		personalProvider, personalModel, err = m.fadaServer.ResolveFadaBrowserChat(primary.ctx, primary.client, primary.loop.UUID())
		if err != nil {
			sendChatError(requests, protocol.ErrUnavailable, "Chọn Agent cá nhân, sau đó kết nối và kiểm tra model trong Thiết lập AI.")
			return
		}
	}
""")
    replace(chat, "\tgate := m.applyTeamWorkGate(runCtxBase, params, loop, sessionKey)", """	gate := chatTeamWorkGateOutcome{message: params.Message}
	if personalProvider == nil {
		gate = m.applyTeamWorkGate(runCtxBase, params, loop, sessionKey)
	}""")
    insert(chat, "\t\t\tSessionKey:        sessionKey,", "\t\t\tProviderOverride: personalProvider,\n\t\t\tModelOverride: personalModel,\n")
    replace(chat, 'if label := m.sessions.GetLabel(primary.ctx, sessionKey); label == "" {',
            'if label := m.sessions.GetLabel(primary.ctx, sessionKey); personalProvider == nil && label == "" {')
    replace(chat, 'if m.audioMgr != nil && content != "" {',
            'if personalProvider == nil && m.audioMgr != nil && content != "" {')
    insert(gateway / "cmd/gateway_methods.go", "\tchatMethods.SetAudioManager", "\tchatMethods.SetFadaServer(server)\n")
    web = destination / "GoClaw-Gateway/ui/web/src"
    overview = web / "pages/overview/overview-page.tsx"
    insert(overview, 'import { useAuthStore }', 'import { useFadaModelStatus } from "@/pages/fada-work/personal-model-form";\n')
    insert(overview, "  const hasNoProviders =", """  const personalFada = useAuthStore(s => s.tenantSlug === "fada" && s.role === "operator");
  const personalModel = useFadaModelStatus(personalFada);
""")
    insert(overview, "          {/* Provider warning */}", """          {personalFada && personalModel && (
            <Alert>
              <AlertTitle>{personalModel.model ? "AI cá nhân · " + personalModel.model : "Thiết lập AI cá nhân"}</AlertTitle>
              <AlertDescription>
                <Link to={ROUTES.SETUP} className="font-medium underline underline-offset-4">
                  {personalModel.model ? "Đổi model hoặc kết nối" : "Kết nối và kiểm tra model"}
                </Link>
              </AlertDescription>
            </Alert>
          )}
""")
    replace(overview, "{(hasNoProviders || hasNoEnabledProviders) && (",
            "{!personalFada && (hasNoProviders || hasNoEnabledProviders) && (")
    replace(overview, "enabledProviderCount={enabledProviders.length}",
            "enabledProviderCount={personalFada ? Number(!!personalModel?.model) : enabledProviders.length}")
    pairing_count = web / "hooks/use-pending-pairings-count.ts"
    insert(pairing_count, "  const [pendingCount", '  const canList = useAuthStore(s => s.role === "owner" || s.role === "admin");\n')
    replace(pairing_count, "if (!connected) return;", "if (!connected || !canList) return;")
    replace(pairing_count, "[ws, connected]);", "[ws, connected, canList]);")
    replace(pairing_count, "if (showToast) {", "if (showToast && canList) {")
    replace(pairing_count, "[fetchCount, showToast],", "[fetchCount, showToast, canList],")
    insert(
        web / "components/providers/ws-provider.tsx",
        '          // Fetch tenant memberships asynchronously',
        '          if (client.tenantSlug === "fada" && !client.isOwner) {\n'
        '            localStorage.setItem(LOCAL_STORAGE_KEYS.TENANT_ID, client.tenantId);\n'
        '            store.setTenantSelected(true);\n'
        '          }\n',
    )
    insert(
        web / "pages/login/pairing-form.tsx",
        '      if (frame.type !== "res" || !frame.ok || !frame.payload) return;',
        """      if (frame.type === "res" && frame.ok === false) {
        setError(t("pairing.errorCannotConnect"));
        setStatus("idle");
        ws.close();
        return;
      }
""",
    )
    setup = web / "pages/setup/setup-page.tsx"
    replace(setup, 'import { useNavigate } from "react-router";',
            'import { useLocation, useNavigate } from "react-router";')
    insert(setup, 'import { SetupLayout }',
           'import { FadaAISetup } from "@/pages/fada-work/ai-setup";\n')
    insert(setup, '  const { currentTenantId, currentTenantSlug } = useTenants();',
           '  const personalFada = useAuthStore(s => s.connected && s.tenantSlug === "fada" && s.role === "operator");\n'
           '  const fromFadaProfile = useLocation().state?.fromFadaProfile === true;\n')
    replace(setup, 'if (currentStep === ("complete" as SetupStep)) {',
            'if (!personalFada && currentStep === ("complete" as SetupStep)) {')
    replace(setup, '[currentStep, loading, initialized, navigate]',
            '[currentStep, loading, initialized, navigate, personalFada]')
    insert(setup, "  const completedSteps: number[] = [];", """  if (personalFada) {
    return (
      <SetupLayout>
        <FadaAISetup onFinish={() => {
          markSetupSkipped({ userId, tenantId: currentTenantId, tenantSlug: currentTenantSlug });
          navigate(fromFadaProfile ? "/fada/profile" : "/fada/work", { replace: true });
        }} />
      </SetupLayout>
    );
  }

""")
    wire_resource_creation(gateway, web)
    module = web / "pages/fada-work"
    module.mkdir()
    for component in ("work-board.tsx", "task-ai.tsx", "personal-model-form.tsx", "accounts-page.tsx", "ai-setup.tsx",
                      "profile-page.tsx", "password-login.tsx"):
        copyfile(Path(__file__).with_name(component), module / component)
    routes = web / "routes.tsx"
    insert(routes, "const TeamsPage = lazyWithRetry(() =>",
           'const FadaProfilePage = lazyWithRetry(() =>\n'
           '  import("@/pages/fada-work/profile-page").then((m) => ({ default: m.FadaProfilePage })),\n'
           ');\n')
    insert(routes, '          <Route path={ROUTES.TEAMS} element={<TeamsPage key="list" />} />',
           '          <Route path="/fada/profile" element={<FadaProfilePage />} />\n')
    insert(
        routes,
        "const TeamsPage = lazyWithRetry(() =>",
        'const FadaAccountsPage = lazyWithRetry(() =>\n'
        '  import("@/pages/fada-work/accounts-page").then((m) => ({ default: m.FadaAccountsPage })),\n'
        ');\n',
    )
    insert(
        routes,
        "const TeamsPage = lazyWithRetry(() =>",
        'const FadaWorkBoard = lazyWithRetry(() =>\n'
        '  import("@/pages/fada-work/work-board").then((m) => ({ default: m.FadaWorkBoard })),\n'
        ');\n',
    )
    insert(
        routes,
        '          <Route path={ROUTES.TEAMS} element={<TeamsPage key="list" />} />',
        '          <Route path="/fada/work" element={<FadaWorkBoard />} />\n',
    )
    insert(
        routes,
        '          <Route path="/fada/work" element={<FadaWorkBoard />} />',
        '          <Route path="/fada/accounts" element={<FadaAccountsPage />} />\n',
    )
    insert(
        web / "components/layout/sidebar.tsx",
        "          <SidebarItem to={ROUTES.TEAMS}",
        '          <SidebarItem to="/fada/work" icon={ClipboardList} label="Công việc Fada" collapsed={collapsed} />\n',
    )
    sidebar = web / "components/layout/sidebar.tsx"
    for route in ("CHANNELS", "NODES", "BUILTIN_TOOLS", "MCP", "STORAGE", "LOGS"):
        line = next(item for item in sidebar.read_text(encoding="utf8").splitlines()
                    if f"<SidebarItem to={{ROUTES.{route}}}" in item)
        replace(sidebar, line, "          {isAdmin && (" + line.strip() + ")}")
    topbar = web / "components/layout/topbar.tsx"
    insert(topbar, "  const userId = useAuthStore((s) => s.userId);",
           '  const fadaAccount = useAuthStore((s) => s.tenantSlug === "fada" && !!s.senderID && !s.token);\n')
    insert(topbar, "          {/* API Keys shortcut */}", """          {fadaAccount && (
            <button
              onClick={() => { setOpen(false); navigate("/fada/profile"); }}
              className="flex w-full cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 text-sm hover:bg-accent"
            >
              <User className="h-3.5 w-3.5 shrink-0" />
              <span>Tài khoản của tôi</span>
            </button>
          )}

""")
    start = topbar.read_text(encoding="utf8").split("          {/* API Keys shortcut */}\n", 1)[1].split("\n\n", 1)[0]
    replace(topbar, start, '          {!fadaAccount && (\n' + start + '\n          )}')
    login = web / "pages/login/login-page.tsx"
    insert(login, 'import { LoginLayout }', 'import { FadaPasswordLogin } from "@/pages/fada-work/password-login";\n')
    replace(login, '      ) : (\n        <PairingForm', '      ) : mode === "password" ? (\n'
            '        <FadaPasswordLogin onSignedIn={handlePairingApproved} />\n'
            '      ) : (\n        <PairingForm')
    tabs = web / "pages/login/login-tabs.tsx"
    replace(tabs, 'type LoginMode = "token" | "pairing";', 'type LoginMode = "token" | "pairing" | "password";')
    insert(tabs, "    </div>", """      <button
        type="button"
        onClick={() => onModeChange("password")}
        className={`flex-1 rounded-sm px-3 py-1.5 text-sm font-medium transition-colors ${
          mode === "password"
            ? "bg-background text-foreground shadow-sm"
            : "text-muted-foreground hover:text-foreground"
        }`}
      >
        Mật khẩu
      </button>
""")
    auth = web / "stores/use-auth-store.ts"
    replace(auth, "set({ token, userId });", 'set({ token, userId, senderID: "" });')
    replace(auth, "set({ senderID, userId });", 'set({ senderID, userId, token: "" });')


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    prepare(args.archive, args.destination)
