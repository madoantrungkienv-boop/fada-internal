import { useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useHttp } from "@/hooks/use-ws";

export type PersonalModelConnection = { connected: boolean; kind?: string; model?: string; agent_id?: string };
export const personalModelPath = "/v1/fada-work/model";

export function PersonalModelForm({ initialKind, onSave }: {
  initialKind?: string;
  onSave: (connection: PersonalModelConnection) => void;
}) {
  const http = useHttp();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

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
        <select className="rounded-md border bg-background p-2" name="kind" defaultValue={initialKind || "openai"}>
          <option value="openai">OpenAI</option>
          <option value="openrouter">OpenRouter</option>
        </select>
      </label>
      <label className="grid gap-1 text-sm">API key
        <Input name="credential" type="password" autoComplete="off" required />
      </label>
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      <Button type="submit" disabled={busy}>{busy ? "Đang lưu…" : "Lưu kết nối"}</Button>
    </form>
  );
}
