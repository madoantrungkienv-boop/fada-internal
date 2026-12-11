import { useEffect, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Combobox } from "@/components/ui/combobox";
import { useHttp } from "@/hooks/use-ws";
import { AgentCreateDialog } from "@/pages/agents/agent-create-dialog";
import { useAgents } from "@/pages/agents/hooks/use-agents";
import { SetupStepper } from "@/pages/setup/setup-stepper";
import { PersonalModelForm, personalModelPath, type PersonalModelConnection } from "./personal-model-form";

type Resource = { id: string; name: string };

export function FadaAISetup({ onFinish }: { onFinish: () => void }) {
  const http = useHttp();
  const { createAgent } = useAgents();
  const [step, setStep] = useState<1 | 2 | 3>(1);
  const [connection, setConnection] = useState<PersonalModelConnection>();
  const [model, setModel] = useState("");
  const [catalog, setCatalog] = useState<string[]>([]);
  const [agents, setAgents] = useState<Resource[]>([]);
  const [agent, setAgent] = useState("");
  const [createOpen, setCreateOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    http.get<PersonalModelConnection>(personalModelPath).then(value => {
      if (!active) return;
      setConnection(value);
      setModel(value.model || "");
      setAgent(value.agent_id || "");
    }).catch(() => { if (active) setError("Chưa tải được kết nối hiện tại."); });
    return () => { active = false; };
  }, [http]);

  useEffect(() => {
    if (step !== 2) return;
    let active = true;
    setCatalog([]);
    http.get<string[]>(personalModelPath + "/catalog").then(items => {
      if (active) setCatalog(items);
    }).catch(() => { if (active) setError("Chưa tải được danh sách model. Bạn vẫn có thể nhập tên model và chạy kiểm tra."); });
    return () => { active = false; };
  }, [http, step]);

  const loadAgents = async () => {
    const available = await http.get<Resource[]>("/v1/fada-work/agents");
    setAgents(available);
    return available;
  };

  async function verify(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      await http.patch(personalModelPath, { model: model.trim() });
      const available = await loadAgents();
      if (!available.some(item => item.id === agent)) setAgent("");
      setStep(3);
    } catch {
      setError("Model chưa trả kết quả. Hãy kiểm tra API key, tên model hoặc hạn mức rồi thử lại.");
    } finally {
      setBusy(false);
    }
  }

  async function finish() {
    setError("");
    setBusy(true);
    try {
      await http.patch(personalModelPath, { agent_id: agent });
      onFinish();
    } catch {
      setError("Chưa lưu được Agent. Kiểm tra quyền sử dụng Agent rồi thử lại.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <SetupStepper currentStep={step} completedSteps={step === 3 ? [1, 2] : step === 2 ? [1] : []} />
      <Card><CardContent className="space-y-4 pt-4">
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        {step === 1 && <>
          <h2 className="text-lg font-semibold">Kết nối AI cá nhân</h2>
          <p className="text-sm text-muted-foreground">Chọn nhà cung cấp và nhập API key của bạn. ChatGPT Subscription chưa khả dụng cho kết nối cá nhân trên Fada.</p>
          <PersonalModelForm initialKind={connection?.kind} onSave={value => {
            setConnection(value);
            setModel("");
            setAgent("");
            setError("");
            setStep(2);
          }} />
          {connection?.connected && <Button variant="outline" onClick={() => { setError(""); setStep(2); }}>Dùng kết nối đã lưu</Button>}
        </>}
        {step === 2 && <>
          <h2 className="text-lg font-semibold">Chọn model</h2>
          <form className="space-y-3" onSubmit={event => void verify(event)}>
            <div className="grid gap-1 text-sm">
              <span>Model</span>
              <Combobox value={model} onChange={setModel} options={catalog.map(value => ({ value, label: value }))}
                placeholder="Nhập hoặc chọn model" />
            </div>
            <p className="text-sm text-muted-foreground">Nút kiểm tra gửi một yêu cầu ngắn bằng kết nối cá nhân của bạn.</p>
            <Button type="submit" disabled={busy || !model.trim() || model.trim().length > 128}>
              {busy ? "Đang kiểm tra…" : "Kiểm tra và lưu model"}
            </Button>
          </form>
        </>}
        {step === 3 && <>
          <h2 className="text-lg font-semibold">Chọn Agent GoClaw</h2>
          <label className="grid gap-1 text-sm">Agent mặc định
            <select className="rounded-md border bg-background p-2" value={agent} onChange={e => setAgent(e.target.value)}>
              <option value="">Chọn Agent</option>
              {agents.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select>
          </label>
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" onClick={() => setCreateOpen(true)}>Tạo Agent</Button>
            <Button disabled={busy || !agent} onClick={() => void finish()}>Lưu và vào Công việc Fada</Button>
          </div>
          <AgentCreateDialog open={createOpen} onOpenChange={setCreateOpen} initialModel={model}
            onCreate={async data => {
              const created = await createAgent(data);
              const available = await loadAgents();
              if (available.some(item => item.id === created.id)) setAgent(created.id);
            }} />
        </>}
        <div className="flex flex-wrap gap-2">
          {step > 1 && <Button variant="ghost" disabled={busy} onClick={() => {
            setError("");
            setStep(step === 3 ? 2 : 1);
          }}>Quay lại</Button>}
          <Button variant="ghost" disabled={busy} onClick={onFinish}>Vào Công việc Fada</Button>
        </div>
      </CardContent></Card>
    </>
  );
}
