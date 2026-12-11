import { useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

export function FadaPasswordLogin({ onSignedIn }: { onSignedIn: (senderID: string, userId: string) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    setBusy(true);
    setError("");
    try {
      const response = await fetch("/v1/fada-work/password/session", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username: data.get("username"), password: data.get("password") }),
      });
      if (!response.ok) {
        setError(response.status === 429 ? "Thử đăng nhập lại sau ít phút." :
          response.status === 401 ? "Tên đăng nhập hoặc mật khẩu chưa đúng." : "Chưa thể đăng nhập. Hãy thử lại.");
        return;
      }
      const session: { sender_id: string; user_id: string } = await response.json();
      form.reset();
      onSignedIn(session.sender_id, session.user_id);
    } catch {
      setError("Chưa thể kết nối Fada. Hãy thử lại.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={event => void signIn(event)} className="mt-4 space-y-4">
      <label className="grid gap-1 text-sm">Tên đăng nhập
        <Input name="username" autoComplete="username" maxLength={80} required />
      </label>
      <label className="grid gap-1 text-sm">Mật khẩu
        <Input name="password" type="password" autoComplete="current-password" required />
      </label>
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      <Button className="w-full" type="submit" disabled={busy}>{busy ? "Đang đăng nhập…" : "Đăng nhập"}</Button>
      <p className="text-xs text-muted-foreground">Lần đầu, dùng Ghép nối rồi đặt tên đăng nhập và mật khẩu trong Tài khoản của tôi.</p>
    </form>
  );
}
