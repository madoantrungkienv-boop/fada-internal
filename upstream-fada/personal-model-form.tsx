import { useEffect, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useHttp } from "@/hooks/use-ws";

export type PersonalModelConnection = { connected: boolean; kind?: string; provider_label?: string; model?: string; agent_id?: string };
export const personalModelPath = "/v1/fada-work/model";
export function useFadaModelStatus(enabled: boolean) {
  const http = useHttp();
  const [connection, setConnection] = useState<PersonalModelConnection>();
  useEffect(() => {
    if (!enabled) return;
    let active = true;
    void http.get<PersonalModelConnection>(personalModelPath).then(value => {
      if (active) setConnection(value);
    }).catch(() => { if (active) setConnection(undefined); });
    return () => { active = false; };
  }, [enabled, http]);
  return enabled ? connection : undefined;
}

type Provider = { kind: string; label: string };
const keyPages: Record<string, string> = {
  openai: "https://platform.openai.com/api-keys",
  openrouter: "https://openrouter.ai/settings/keys",
  anthropic_native: "https://platform.claude.com/settings/keys",
  gemini_native: "https://aistudio.google.com/apikey",
  moonshot: "https://platform.kimi.ai/docs/get-your-api-key",
  cohere: "https://dashboard.cohere.com/api-keys",
  ollama_cloud: "https://ollama.com/settings/keys",
};

export function PersonalModelForm({ initialKind, onSave }: {
  initialKind?: string;
  onSave: (connection: PersonalModelConnection) => void;
}) {
  const http = useHttp();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [presets, setPresets] = useState<Provider[]>([]);
  const [loadFailed, setLoadFailed] = useState(false);
  const [chosenKind, setChosenKind] = useState("");
  const kind = chosenKind || initialKind || "openai";
  const keyPage = keyPages[kind];

  useEffect(() => {
    let active = true;
    http.get<Provider[]>(personalModelPath + "/providers")
      .then(items => { if (active) setPresets(items); })
      .catch(() => { if (active) setLoadFailed(true); });
    return () => { active = false; };
  }, [http]);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    setBusy(true);
    setError("");
    try {
      const connection = await http.put<PersonalModelConnection>(personalModelPath, {
        kind: data.get("kind"),
        credential: data.get("credential"),
      });
      form.reset();
      onSave(connection);
    } catch {
      setError("Chưa lưu được kết nối model cá nhân. Kiểm tra API key và thử lại.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={save} className="grid gap-3">
      <label className="grid gap-1 text-sm">Nhà cung cấp API
        <select className="rounded-md border bg-background p-2" name="kind"
          value={presets.length ? kind : ""} onChange={event => setChosenKind(event.target.value)} disabled={!presets.length}>
          {presets.map(provider => <option key={provider.kind} value={provider.kind}>{provider.label}</option>)}
        </select>
      </label>
      <label className="grid gap-1 text-sm">API key
        <Input name="credential" type="password" autoComplete="off" required />
      </label>
      {keyPage && <a className="w-fit text-sm text-primary underline" href={keyPage} target="_blank"
        rel="noopener noreferrer">Mở trang lấy API key</a>}
      {(error || loadFailed) && <p role="alert" className="text-sm text-destructive">
        {error || "Chưa tải được danh sách nhà cung cấp. Hãy tải lại trang."}
      </p>}
      <Button type="submit" disabled={busy || !presets.length}>{busy ? "Đang lưu…" : "Lưu kết nối"}</Button>
    </form>
  );
}
