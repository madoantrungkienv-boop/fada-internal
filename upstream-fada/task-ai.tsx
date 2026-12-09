import { useEffect, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useHttp } from "@/hooks/use-ws";

type Resource = { id: string; name: string };
type Connection = { connected: boolean; kind?: string };
const base = "/v1/fada-work";

export function TaskAI({ id, revision, onDraft }: {
  id: string; revision: number; onDraft: (content: string) => void;
}) {
  const http = useHttp();
  const [connection, setConnection] = useState<Connection>();
  const [agents, setAgents] = useState<Resource[]>([]);
  const [skills, setSkills] = useState<Resource[]>([]);
  const [agent, setAgent] = useState("");
  const [skill, setSkill] = useState("");
  const [model, setModel] = useState("");
  const [configuring, setConfiguring] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  useEffect(() => {
    let active = true;
    Promise.all([http.get<Connection>(base + "/model"), http.get<Resource[]>(base + "/agents")])
      .then(([status, available]) => {
        if (!active) return;
        setConnection(status);
        setAgents(available);
      })
      .catch(() => { if (active) setMessage("Chưa tải được công cụ AI. Bạn vẫn có thể nhập và nộp kết quả."); });
    return () => { active = false; };
  }, [http]);

  useEffect(() => {
    if (!agent) return;
    let active = true;
    http.get<Resource[]>(base + "/skills", { agent })
      .then(available => { if (active) setSkills(available); })
      .catch(() => { if (active) setMessage("Chưa tải được skill của agent này."); });
    return () => { active = false; };
  }, [agent, http]);

  async function saveModel(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    setBusy(true);
    setMessage("");
    try {
      setConnection(await http.put(base + "/model", {
        kind: data.get("kind"), credential: data.get("credential"),
      }));
      form.reset();
      setConfiguring(false);
    } catch {
      setMessage("Chưa lưu được kết nối model cá nhân.");
    } finally {
      setBusy(false);
    }
  }

  async function disconnect() {
    setBusy(true);
    setMessage("");
    try {
      setConnection(await http.delete(base + "/model"));
    } catch {
      setMessage("Chưa ngắt được kết nối model cá nhân.");
    } finally {
      setBusy(false);
    }
  }

  async function run() {
    setBusy(true);
    setMessage("");
    try {
      const draft = await http.post<{ content: string }>(base + "/" + id + "/run", { agent, skill, model, revision });
      onDraft(draft.content);
    } catch {
      setMessage("Chưa chạy được AI. Kiểm tra model, kết nối và trạng thái công việc.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="space-y-3 rounded-md border p-3">
      <h3 className="font-semibold">Làm việc với AI</h3>
      {message && <p role="status" className="text-sm">{message}</p>}
      {connection && <div className="flex flex-wrap items-center gap-2">
        {connection.connected && <span className="text-sm">Đã lưu kết nối {connection.kind}</span>}
        <Button variant="outline" disabled={busy} onClick={() => setConfiguring(!configuring)}>
          {connection.connected ? "Đổi kết nối model" : "Kết nối model"}
        </Button>
        {connection.connected && <Button variant="ghost" disabled={busy} onClick={() => void disconnect()}>Ngắt kết nối</Button>}
      </div>}
      {configuring && <form onSubmit={saveModel} className="grid gap-2">
        <label className="grid gap-1">Nhà cung cấp
          <select className="rounded-md border bg-background p-2" name="kind" defaultValue={connection?.kind || "openai"}>
            <option value="openai">OpenAI</option>
            <option value="openrouter">OpenRouter</option>
          </select>
        </label>
        <label className="grid gap-1">API key<Input name="credential" type="password" autoComplete="off" required /></label>
        <Button type="submit" disabled={busy}>Lưu kết nối</Button>
      </form>}
      <div className="grid gap-2 sm:grid-cols-3">
        <label className="grid gap-1">Agent GoClaw
          <select className="rounded-md border bg-background p-2" value={agent}
            onChange={event => { setAgent(event.target.value); setSkill(""); setSkills([]); }}>
            <option value="">Chọn agent</option>
            {agents.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>
        </label>
        <label className="grid gap-1">Skill GoClaw
          <select className="rounded-md border bg-background p-2" value={skill} onChange={event => setSkill(event.target.value)}>
            <option value="">Không chọn skill</option>
            {skills.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>
        </label>
        <label className="grid gap-1">Tên model<Input value={model} maxLength={128}
          onChange={event => setModel(event.target.value)} /></label>
      </div>
      <Button disabled={busy || !connection?.connected || !agent || !model.trim()} onClick={() => void run()}>
        {busy ? "Đang xử lý…" : "Chạy agent"}
      </Button>
    </section>
  );
}
