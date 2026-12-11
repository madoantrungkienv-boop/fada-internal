import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { PageHeader } from "@/components/shared/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { useHttp } from "@/hooks/use-ws";
import { personalModelPath, type PersonalModelConnection } from "./personal-model-form";

const path = "/v1/fada-work/profile";
type Profile = { user_id: string; display_name: string; username: string; has_password: boolean };
const errors: Record<string, string> = {
  invalid_profile: "Kiểm tra tên đăng nhập và độ dài mật khẩu.",
  username_required: "Hãy nhập tên đăng nhập.",
  username_in_use: "Tên đăng nhập này đã được sử dụng.",
  current_password_invalid: "Mật khẩu hiện tại chưa đúng.",
  browser_session_required: "Hãy vào Fada bằng Ghép nối hoặc Mật khẩu để chỉnh sửa tài khoản.",
};

export function FadaProfilePage() {
  const http = useHttp();
  const [profile, setProfile] = useState<Profile>();
  const [model, setModel] = useState<PersonalModelConnection>();
  const [error, setError] = useState("");
  const [modelError, setModelError] = useState(false);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    void http.get<Profile>(path).then(setProfile).catch(() => setError("Chưa tải được tài khoản."));
    void http.get<PersonalModelConnection>(personalModelPath).then(setModel).catch(() => setModelError(true));
  }, [http]);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setNotice("");
    const form = event.currentTarget;
    const values = new FormData(form);
    const password = values.get("new_password");
    if (password !== values.get("confirm_password")) {
      setError("Hai lần nhập mật khẩu mới chưa khớp.");
      return;
    }
    setBusy(true);
    try {
      const updated = await http.patch<Profile>(path, {
        display_name: values.get("display_name"),
        username: values.get("username"),
        current_password: values.get("current_password") || "",
        new_password: password,
      });
      form.reset();
      setProfile(updated);
      setNotice("Đã lưu thông tin tài khoản.");
    } catch (err) {
      setError(errors[err instanceof Error ? err.message : ""] || "Chưa lưu được thông tin tài khoản.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="mx-auto max-w-3xl space-y-4 p-4 sm:p-6">
      <PageHeader title="Tài khoản của tôi" />
      {profile && <Card><CardContent className="space-y-4 pt-4">
        <h2 className="font-semibold">Thông tin đăng nhập</h2>
        <p className="break-all text-sm text-muted-foreground">User ID dùng để Ghép nối · {profile.user_id}</p>
        <form key={JSON.stringify(profile)} onSubmit={event => void save(event)} className="grid gap-4">
          <label className="grid gap-1 text-sm">Tên hiển thị
            <Input name="display_name" defaultValue={profile.display_name} maxLength={100} required />
          </label>
          <label className="grid gap-1 text-sm">Tên đăng nhập
            <Input name="username" defaultValue={profile.username} autoComplete="username" pattern="[A-Za-z0-9][A-Za-z0-9_.\-]{2,79}" maxLength={80} />
            <span className="text-xs text-muted-foreground">Từ 3 ký tự. Dùng chữ không dấu, số, dấu chấm, gạch dưới hoặc gạch ngang.</span>
          </label>
          {profile.has_password && <label className="grid gap-1 text-sm">Mật khẩu hiện tại
            <Input name="current_password" type="password" autoComplete="current-password" />
            <span className="text-xs text-muted-foreground">Nhập khi đổi tên đăng nhập hoặc mật khẩu.</span>
          </label>}
          <div className="grid gap-4 sm:grid-cols-2">
            <label className="grid gap-1 text-sm">Mật khẩu mới
              <Input name="new_password" type="password" autoComplete="new-password" minLength={12} />
            </label>
            <label className="grid gap-1 text-sm">Nhập lại mật khẩu mới
              <Input name="confirm_password" type="password" autoComplete="new-password" />
            </label>
          </div>
          <p className="text-xs text-muted-foreground">Dùng ít nhất 12 ký tự. Để trống khi chỉ cập nhật thông tin khác.</p>
          <Button className="justify-self-start" type="submit" disabled={busy}>{busy ? "Đang lưu…" : "Lưu tài khoản"}</Button>
        </form>
      </CardContent></Card>}
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      {notice && <p role="status" className="text-sm">{notice}</p>}
      <Card><CardContent className="space-y-3 pt-4">
        <h2 className="font-semibold">AI cá nhân</h2>
        <p className="text-sm text-muted-foreground">{modelError ? "Chưa tải được trạng thái AI." : !model ? "Đang tải…" :
          model.connected ? (model.kind === "openrouter" ? "OpenRouter" : "OpenAI") + " · " + (model.model || "Chưa chọn model") : "Chưa kết nối."}</p>
        <Button variant="outline" asChild><Link to="/setup" state={{ fromFadaProfile: true }}>Đổi model hoặc kết nối AI</Link></Button>
      </CardContent></Card>
    </main>
  );
}
