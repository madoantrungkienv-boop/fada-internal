import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { PageHeader } from "@/components/shared/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { useHttp } from "@/hooks/use-ws";

const base = "/v1/fada-work/accounts";
type Account = { user_id: string; display_name: string; role: string };
type Accounts = { accounts: Account[]; pending: string[] };
const roleName: Record<string, string> = { owner: "Chủ Fada", admin: "Admin", member: "Thành viên", operator: "Thành viên", viewer: "Chỉ xem" };

export function FadaAccountsPage() {
  const http = useHttp();
  const [data, setData] = useState<Accounts>();
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => http.get<Accounts>(base).then(setData), [http]);
  useEffect(() => {
    void load().catch(() => setError("Chỉ Chủ Fada có quyền quản lý tài khoản."));
  }, [load]);

  async function save(action: () => Promise<unknown>, message: string) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await action();
      setNotice(message);
      await load();
    } catch {
      setError("Chưa cập nhật được. Kiểm tra thông tin rồi tải lại danh sách.");
    } finally {
      setBusy(false);
    }
  }

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const values = new FormData(form);
    await save(async () => {
      await http.post(base, { display_name: values.get("name"), role: values.get("role") });
      form.reset();
    }, "Đã tạo tài khoản. Gửi User ID trong danh sách cho người dùng để Ghép nối.");
  }

  function changeRole(event: FormEvent<HTMLFormElement>, account: Account) {
    event.preventDefault();
    const role = new FormData(event.currentTarget).get("role");
    void save(() => http.patch(base + "/" + account.user_id, { role }), "Đã lưu vai trò.");
  }

  function approve(event: FormEvent<HTMLFormElement>, account: Account) {
    event.preventDefault();
    const form = event.currentTarget;
    const code = String(new FormData(form).get("code")).trim().toUpperCase();
    void save(async () => {
      await http.post(base + "/pairing", { user_id: account.user_id, code });
      form.reset();
    }, "Đã duyệt Ghép nối.");
  }

  return (
    <main className="space-y-4 p-4 sm:p-6">
      <PageHeader title="Thành viên Fada" actions={
        <Button asChild variant="outline"><Link to="/fada/work">Công việc Fada</Link></Button>
      } />
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      {notice && <p role="status" className="text-sm">{notice}</p>}
      {data && <>
        <Card><CardContent className="pt-4">
          <form className="grid gap-3 sm:grid-cols-[1fr_auto_auto] sm:items-end" onSubmit={event => void create(event)}>
            <label className="grid gap-1 text-sm">Tên hiển thị<Input name="name" required maxLength={100} /></label>
            <label className="grid gap-1 text-sm">Vai trò khi tạo
              <select name="role" defaultValue="member" className="h-9 rounded-md border bg-background px-3">
                <option value="member">Thành viên</option>
                <option value="admin">Admin</option>
              </select>
            </label>
            <Button disabled={busy} type="submit">Tạo tài khoản</Button>
          </form>
          <p className="mt-3 text-sm text-muted-foreground">Admin phụ trách giao việc và duyệt bài. Chủ Fada quản lý tài khoản.</p>
        </CardContent></Card>
        <Button variant="outline" disabled={busy} onClick={() => void save(async () => {}, "Đã tải danh sách.")}>Tải lại danh sách</Button>
        <ul className="space-y-2">
          {data.accounts.map(account => (
            <li key={account.user_id} className="grid gap-3 rounded-lg border p-3 sm:grid-cols-[1fr_auto]">
              <div className="min-w-0">
                <strong className="break-words">{account.display_name || roleName[account.role]}</strong>
                <p className="break-all text-sm text-muted-foreground">{account.user_id}</p>
              </div>
              {account.role === "owner" ? <span>Chủ Fada</span> : <form
                className="flex flex-wrap items-end gap-2"
                onSubmit={event => changeRole(event, account)}>
                <label className="grid gap-1 text-sm">Vai trò
                  <select name="role" key={account.role} defaultValue={account.role === "admin" ? "admin" : "member"}
                    className="h-9 rounded-md border bg-background px-3">
                    <option value="member">Thành viên</option>
                    <option value="admin">Admin</option>
                  </select>
                </label>
                <Button disabled={busy} type="submit" variant="outline">Lưu vai trò</Button>
              </form>}
              {account.role !== "owner" && data.pending.includes(account.user_id) && <form
                className="flex flex-wrap items-end gap-2 sm:col-span-2"
                onSubmit={event => approve(event, account)}>
                <label className="grid gap-1 text-sm">Mã Ghép nối do thành viên gửi
                  <Input name="code" maxLength={8} minLength={8} required autoComplete="off" />
                </label>
                <Button disabled={busy} type="submit" variant="outline">Duyệt Ghép nối</Button>
              </form>}
            </li>
          ))}
        </ul>
      </>}
    </main>
  );
}
