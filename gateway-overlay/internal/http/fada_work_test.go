package http

import (
	"context"
	"database/sql"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"

	"github.com/google/uuid"
	_ "github.com/lib/pq"
	"github.com/nextlevelbuilder/goclaw/internal/providers"
	"github.com/nextlevelbuilder/goclaw/internal/store"
	"github.com/nextlevelbuilder/goclaw/internal/store/pg"
)

type fadaTaskTestModel struct {
	t     *testing.T
	calls int
}

func (m *fadaTaskTestModel) Name() string         { return "fada-personal-test" }
func (m *fadaTaskTestModel) DefaultModel() string { return "test-model" }
func (m *fadaTaskTestModel) Chat(ctx context.Context, req providers.ChatRequest) (*providers.ChatResponse, error) {
	m.calls++
	var prompt strings.Builder
	for _, message := range req.Messages {
		prompt.WriteString(message.Content)
	}
	for _, expected := range []string{"fada-native-agent-instructions", "fada-native-skill-instructions", "fada-native-task-brief"} {
		if !strings.Contains(prompt.String(), expected) {
			m.t.Errorf("native runner dropped %s", expected)
		}
	}
	if len(req.Tools) != 0 {
		m.t.Error("work runtime enabled tools outside the tested scope")
	}
	return &providers.ChatResponse{Content: "fada-native-draft"}, nil
}
func (m *fadaTaskTestModel) ChatStream(ctx context.Context, req providers.ChatRequest, _ func(providers.StreamChunk)) (*providers.ChatResponse, error) {
	return m.Chat(ctx, req)
}

func TestFadaNativeWorkUsesManagedResources(t *testing.T) {
	file := os.Getenv("FADA_WORK_TEST_DSN_FILE")
	if file == "" {
		t.Skip("requires a disposable Fada PostgreSQL fixture")
	}
	secret, err := os.ReadFile(file)
	if err != nil {
		t.Fatal("read staging database credentials")
	}
	db, err := sql.Open("postgres", strings.TrimSpace(string(secret)))
	if err != nil {
		t.Fatal("open staging database")
	}
	defer db.Close()
	pg.InitSqlx(db)
	var tenant uuid.UUID
	if err = db.QueryRow("SELECT id FROM tenants WHERE slug='fada' AND current_database()='work_fixture'").Scan(&tenant); err != nil {
		t.Fatalf("need isolated Fada database: %v", err)
	}
	actor := "fada-work-test-" + uuid.NewString()
	ctx := store.WithUserID(store.WithTenantSlug(store.WithTenantID(context.Background(), tenant), "fada"), actor)
	dir := t.TempDir()
	agents, sk := pg.NewPGAgentStore(db), pg.NewPGSkillStore(db, dir)
	handler := &FadaPersonalHandler{}
	handler.ConfigureWork(agents, sk, pg.NewPGSessionStore(db), NewSkillsHandler(sk, dir, dir, "", nil, nil, nil))
	runtime := handler.work
	mux := http.NewServeMux()
	handler.registerWorkRoutes(func(pattern string, handler func(http.ResponseWriter, *http.Request, func(context.Context) bool)) {
		mux.HandleFunc(pattern, func(w http.ResponseWriter, r *http.Request) {
			handler(w, r, func(context.Context) bool { return true })
		})
	}, func(_ http.ResponseWriter, r *http.Request, out any) bool {
		return json.NewDecoder(r.Body).Decode(out) == nil
	}, func(w http.ResponseWriter, data any, err error) {
		if err != nil {
			t.Fatal(err)
		}
		writeJSON(w, http.StatusOK, data)
	}, "/fixture")
	post := func(category, payload string, target any) {
		t.Helper()
		req := httptest.NewRequest(http.MethodPost, "/fixture/work/"+category, strings.NewReader(payload)).WithContext(ctx)
		rec := httptest.NewRecorder()
		mux.ServeHTTP(rec, req)
		if rec.Code >= 300 || json.Unmarshal(rec.Body.Bytes(), target) != nil {
			t.Fatalf("%s create returned %d: %s", category, rec.Code, rec.Body)
		}
	}
	var nativeAgent struct{ ID uuid.UUID }
	var nativeSkill struct{ Slug string }
	post("agents", `{"name":"Native fixture agent","instructions":"fada-native-agent-instructions"}`, &nativeAgent)
	post("skills", `{"name":"Native fixture skill","instructions":"fada-native-skill-instructions"}`, &nativeSkill)
	selected, err := runtime.selectAgent(ctx, nativeAgent.ID)
	if err != nil || !runtime.skillAllowed(ctx, nativeAgent.ID, nativeSkill.Slug) {
		t.Fatalf("owner cannot use resources: %v", err)
	}
	other := store.WithUserID(ctx, "another-test-member")
	if _, err = runtime.selectAgent(other, nativeAgent.ID); err == nil || runtime.skillAllowed(other, nativeAgent.ID, nativeSkill.Slug) {
		t.Fatal("private resource leaked")
	}
	model := &fadaTaskTestModel{t: t}
	response, err := runtime.runAgent(ctx, fadaWorkRun{TaskID: uuid.New(), AgentID: nativeAgent.ID, Skill: nativeSkill.Slug, Message: "fada-native-task-brief", Model: model.DefaultModel()}, selected, model)
	if err != nil || response == nil || response.Content != "fada-native-draft" || model.calls != 1 {
		t.Fatalf("unexpected native loop result: calls=%d result=%#v error=%v", model.calls, response, err)
	}
}
