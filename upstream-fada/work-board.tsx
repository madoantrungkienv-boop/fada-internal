import { Link, useSearchParams } from "react-router";
import { useEffect, useState, type FormEvent } from "react";
import { PageHeader } from "@/components/shared/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { TaskAI } from "./task-ai";
import { useHttp } from "@/hooks/use-ws";

const base = "/v1/fada-work";
const statuses: Record<string, string> = {
  assigned: "Đã giao",
  in_progress: "Đang làm",
  submitted: "Chờ duyệt",
  changes_requested: "Cần sửa",
  approved: "Đã duyệt",
};
const actions: Record<string, string> = {
  assign: "Giao việc",
  accept: "Nhận việc",
  submit: "Nộp bài",
  request_changes: "Yêu cầu sửa",
  approve: "Duyệt",
};

interface Task {
  id: string;
  subject: string;
  brief: string;
  assignee: string;
  due_at: string;
  status: string;
  revision: number;
}

interface TaskEvent {
  revision: number;
  action: string;
  actor: string;
  content: string;
  at: string;
}

interface Board {
  lead: boolean;
  manage_accounts: boolean;
  items: Task[];
  members: { user_id: string; display_name?: string }[];
}

const formatDate = (date: string) => new Date(date).toLocaleString("vi-VN");

export function FadaWorkBoard() {
  const http = useHttp();
  const [search] = useSearchParams();
  const taskID = search.get("task");
  const filter = search.get("filter");
  const [board, setBoard] = useState<Board>();
  const [detail, setDetail] = useState<{ item: Task; events: TaskEvent[] }>();
  const [notice, setNotice] = useState("");
  const [pending, setPending] = useState(false);
  const [content, setContent] = useState("");

  useEffect(() => {
    let active = true;
    http.get<Board>(base)
      .then(data => { if (active) setBoard(data); })
      .catch(() => { if (active) setNotice("Chưa mở được bảng công việc. Kiểm tra quyền Fada rồi tải lại trang."); });
    return () => { active = false; };
  }, [http]);

  useEffect(() => {
    let active = true;
    setDetail(undefined);
    setContent("");
    setNotice("");
    if (!taskID) {
      setPending(false);
      return;
    }
    setPending(true);
    void http.get<{ item: Task; events: TaskEvent[] }>(base + "/" + encodeURIComponent(taskID))
      .then(value => { if (active) setDetail(value); })
      .catch(() => { if (active) setNotice("Công việc không tồn tại hoặc bạn chưa có quyền mở."); })
      .finally(() => { if (active) setPending(false); });
    return () => { active = false; };
  }, [http, taskID]);

  async function openTask(id: string, keepDraft = false) {
    setNotice("");
    setPending(true);
    try {
      setDetail(await http.get(base + "/" + id));
      if (!keepDraft) setContent("");
    } catch {
      setNotice("Không mở được công việc này.");
    } finally {
      setPending(false);
    }
  }

  async function assign(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    setNotice("");
    setPending(true);
    try {
      await http.post(base, {
        subject: data.get("subject"),
        brief: data.get("brief"),
        assignee: data.get("assignee"),
        due_at: new Date(String(data.get("due"))).toISOString(),
      });
      form.reset();
      setBoard(await http.get(base));
    } catch {
      setNotice("Chưa cập nhật được công việc. Tải lại bảng để kiểm tra trước khi giao lại.");
    } finally {
      setPending(false);
    }
  }

  async function transition(action: string) {
    if (!detail) return;
    const path = base + "/" + detail.item.id;
    setNotice("");
    setPending(true);
    try {
      await http.post(path, { action, revision: detail.item.revision, content });
      setDetail(await http.get(path));
      setBoard(await http.get(base));
      setContent("");
    } catch {
      setNotice("Không cập nhật được. Tải lại trạng thái công việc để kiểm tra trước khi thử lại. Nội dung đang nhập vẫn còn.");
    } finally {
      setPending(false);
    }
  }

  const task = detail?.item;
  const overdue = (item: Task) => item.status !== "approved" && Date.parse(item.due_at) < Date.now();
  const items = board?.items || [];
  const filtered = filter === "review" && board?.lead ? items.filter(item => item.status === "submitted") :
    filter === "overdue" ? items.filter(overdue) : items;
  const searchHref = (key: string, value?: string) => {
    const next = new URLSearchParams(search);
    if (value) next.set(key, value);
    else next.delete(key);
    return { search: next.toString() };
  };
  return (
    <main className="space-y-4 p-4 sm:p-6">
      <PageHeader title={board && !board.lead ? "Việc của tôi" : "Công việc Fada"} actions={<div className="flex flex-wrap gap-2">
        <Button asChild variant="outline"><Link to="/setup">Thiết lập AI</Link></Button>
        {board?.lead && <Button asChild variant="outline"><Link to="/fada/accounts">Thành viên</Link></Button>}
      </div>} />
      {notice && <p role="alert" className="text-sm text-destructive">{notice}</p>}
      {!board && !notice && <p role="status">Đang tải công việc…</p>}
      {taskID && !task && (
        <Button asChild variant="ghost"><Link to={searchHref("task")}>Về bảng công việc</Link></Button>
      )}
      {board && !taskID && <>
        <nav aria-label="Lọc công việc" className="flex flex-wrap gap-2">
          <Button asChild variant={!filter ? "secondary" : "outline"}>
            <Link to={searchHref("filter")}>Tất cả ({items.length})</Link>
          </Button>
          <Button asChild variant={filter === "overdue" ? "secondary" : "outline"}>
            <Link to={searchHref("filter", "overdue")}>Quá hạn ({items.filter(overdue).length})</Link>
          </Button>
          {board.lead && <Button asChild variant={filter === "review" ? "secondary" : "outline"}>
            <Link to={searchHref("filter", "review")}>Chờ duyệt ({items.filter(item => item.status === "submitted").length})</Link>
          </Button>}
        </nav>
        {board.lead && <Card><CardContent className="pt-4">
          <form onSubmit={assign} className="grid gap-3">
            <h2 className="font-semibold">Giao việc</h2>
            <label className="grid gap-1">Tên công việc<Input name="subject" required maxLength={240} /></label>
            <label className="grid gap-1">Brief<Textarea name="brief" required maxLength={8000} /></label>
            <div className="grid gap-3 sm:grid-cols-2">
              <label className="grid gap-1">Người phụ trách
                <select name="assignee" className="h-9 rounded-md border bg-background px-3" required defaultValue="">
                  <option value="">Chọn thành viên</option>
                  {board.members.map(member => <option value={member.user_id} key={member.user_id}>
                    {member.display_name || member.user_id}
                  </option>)}
                </select>
              </label>
              <label className="grid gap-1">Hạn hoàn thành<Input type="datetime-local" name="due" required /></label>
            </div>
            <Button type="submit" disabled={pending || !board.members.length}>Giao việc</Button>
            {!board.members.length && <p className="text-sm text-muted-foreground">Chưa có thành viên để giao việc.</p>}
          </form>
        </CardContent></Card>}
        <ul className="grid gap-2">
          {filtered.map(item => <li key={item.id}>
            <Link to={searchHref("task", item.id)}
              className="grid w-full min-w-0 gap-1 rounded-lg border p-3 text-left hover:bg-muted">
              <span className="break-words font-medium">{item.subject}</span>
              <span className="text-sm text-muted-foreground">
                {statuses[item.status]} · {formatDate(item.due_at)}
                {overdue(item) && " · Quá hạn"}
              </span>
            </Link>
          </li>)}
        </ul>
        {!filtered.length && <p>Chưa có công việc trong mục này.</p>}
      </>}
      {board && task && detail && <Card><CardContent className="space-y-4 pt-4">
        <Button asChild variant="ghost"><Link to={searchHref("task")}>Về bảng công việc</Link></Button>
        <h2 className="break-words text-xl font-semibold">{task.subject}</h2>
        {notice && <Button variant="outline" disabled={pending} onClick={() => void openTask(task.id, true)}>Tải lại trạng thái</Button>}
        <p className="text-sm text-muted-foreground">{statuses[task.status]} · {formatDate(task.due_at)}</p>
        <p className="whitespace-pre-wrap break-words">{task.brief}</p>
        {!board.lead && task.status === "assigned" && <Button disabled={pending} onClick={() => void transition("accept")}>Nhận việc</Button>}
        {!board.lead && ["in_progress", "changes_requested"].includes(task.status) &&
          <TaskAI key={task.id} id={task.id} revision={task.revision} onDraft={draft => {
            setContent(existing => existing.trim() ? existing + "\n\n" + draft : draft);
          }} />}
        {((!board.lead && ["in_progress", "changes_requested"].includes(task.status)) || (board.lead && task.status === "submitted")) &&
          <label className="grid gap-1">
            <span id="fada-task-output-label">{board.lead ? "Nhận xét" : "Kết quả công việc"}</span>
            <Textarea aria-labelledby="fada-task-output-label" value={content} maxLength={16000}
              onChange={event => setContent(event.target.value)} />
          </label>}
        {!board.lead && ["in_progress", "changes_requested"].includes(task.status) &&
          <Button disabled={pending || !content.trim()} onClick={() => void transition("submit")}>Nộp bài</Button>}
        {board.lead && task.status === "submitted" && <div className="flex flex-wrap gap-2">
          <Button disabled={pending} onClick={() => void transition("approve")}>Duyệt</Button>
          <Button variant="outline" disabled={pending || !content.trim()} onClick={() => void transition("request_changes")}>Yêu cầu sửa</Button>
        </div>}
        <h3 className="font-semibold">Lịch sử công việc</h3>
        <ol className="space-y-3">
          {detail.events.map(event => <li key={event.revision} className="rounded-md border p-3">
            <p className="text-sm">{actions[event.action]} · {formatDate(event.at)}</p>
            {event.content && <p className="whitespace-pre-wrap break-words">{event.content}</p>}
          </li>)}
        </ol>
      </CardContent></Card>}
    </main>
  );
}
