import { useState, type FormEvent, type ReactNode } from "react";
import { Link, useLocation, useParams } from "react-router";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { useAction, useFadaData } from "./api";
import { useFadaSession } from "./session";

type Fields = Record<string,string>;
type Item = {id:string;name:string;instructions:string;shared?:boolean};
type Member = {email:string;name?:string;role?:string;locked?:boolean};
type Project = {id:number;name:string;topic?:number;native_team_id?:string};
type Work = {id:string;title:string;status:string;due:string;timing:string;project:string;projectId:number;owner:string;assignee:string;managed:boolean;publish:boolean};
type BoardData = {tasks:Work[];states:string[];projects:Project[];people:Member[]};
type Channel = {page_id?:string;label?:string;version?:string};
type JobData = Omit<Work,"owner"|"projectId"|"publish"> & {
  brief:string;dueValue:string;editable:boolean;assigned:boolean;managed:boolean;revision:number;assignmentVersion:number;
  result:string;draft:string;files:{id:string;name:string;media:boolean}[];
  reviews:{actor:string;event:string;note:string}[];mode?:string;ai?:string;
  tools?:{connected:boolean;native?:boolean;agents:Pick<Item,"id"|"name"|"shared">[];skills:Pick<Item,"id"|"name"|"shared">[]};
  requiresPublish:boolean;channel?:Channel;approval?:{page_id:string;asset_id:string};receipt?:{permalink?:string;status:string};
};
type AgentData = {items:Item[];skills:Item[];output?:string;task?:{id:string;title:string;brief:string;mode:string}};
type FormAction = ReturnType<typeof useAction>;
const cell="min-w-0 break-words [overflow-wrap:anywhere]";
const selectStyle="w-full rounded-md border bg-background px-3 py-2 text-sm";
const modeLabel:Record<string,string>={work:"Thực hiện",review:"Kiểm tra bản nộp",publish:"Chuẩn bị đăng"};

function Shell({title,children}:{title:string;children:ReactNode}) {
  return <div className="mx-auto max-w-7xl space-y-4 px-4 py-6 sm:px-7"><h1 className="text-2xl font-semibold">{title}</h1>{children}</div>;
}
function Panel({title,children}:{title:string;children:ReactNode}) {
  return <Card className={cell}><CardHeader><CardTitle role="heading" aria-level={2}>{title}</CardTitle></CardHeader><CardContent className="space-y-3">{children}</CardContent></Card>;
}
function Field({label,children}:{label:string;children:ReactNode}) {
  return <label className="block min-w-0 space-y-1 text-sm"><span>{label}</span>{children}</label>;
}
function Form({path,action,children}:{path:string;action:FormAction;children:ReactNode}) {
  function submit(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const submitter=(event.nativeEvent as SubmitEvent).submitter;
    const fields=Object.fromEntries(new FormData(event.currentTarget,
      submitter instanceof HTMLButtonElement ? submitter : undefined)) as Fields;
    void action.send(path,fields);
  }
  return <form onSubmit={submit} className="space-y-3">{children}</form>;
}
function Status({action}:{action:FormAction}) {
  return action.message?<p role="status" className="rounded-md border px-3 py-2 text-sm">{action.message}</p>:null;
}
function Go({to,children}:{to:string;children:ReactNode}) {
  return <Link to={to} className="text-sm font-medium text-primary underline-offset-4 hover:underline">{children}</Link>;
}
function Waiting({error}:{error:string}) {
  return <p role="status" className="p-6">{error || "Đang tải…"}</p>;
}
function Result({text}:{text:string}) {
  return <div className="whitespace-pre-wrap break-words [overflow-wrap:anywhere]">{text.split("\n").map((line,index)=>{
    const url=/^https?:\/\/[^\s]+$/.test(line)?line:null;
    return <div key={index}>{url?<a className="text-primary underline" href={url} rel="noreferrer" target="_blank">{line}</a>:line||" "}</div>;
  })}</div>;
}

function Projects() {
  const session=useFadaSession();
  type ResourceKind="agent"|"skill";
  type ProjectData={projects:Project[];members:Member[];grants:{project_id:number;email:string}[];
    resources:Record<ResourceKind,{id:string;name:string}[]>;
    shares:{project_id:number;kind:ResourceKind;item_id:string;name:string}[]};
  const {data,error,reload}=useFadaData<ProjectData>("projects");
  const action=useAction(reload);
  if(!data)return <Waiting error={error}/>;
  return <Shell title="Dự án"><Status action={action}/>
    {session?.owner&&<Panel title="Tạo dự án"><Form path="/jobs/projects" action={action}>
      <Field label="Tên dự án"><Input name="name" maxLength={100} required/></Field><Button name="action" value="create">Tạo dự án</Button>
    </Form></Panel>}
    {data.projects.map(p=><Panel key={p.id} title={p.name}>
      {session?.owner&&<><p className="text-sm text-muted-foreground">Quản lý dự án · {data.grants.filter(g=>g.project_id===p.id).map(g=>g.email).join(", ")||"Chưa có"}</p>
      <Form path="/jobs/projects" action={action}><input type="hidden" name="project" value={p.id}/>
        <Field label="Thành viên"><select name="member" className={selectStyle} required><option value="">Chọn thành viên</option>{data.members.map(m=><option key={m.email}>{m.email}</option>)}</select></Field>
        <div className="flex flex-wrap gap-2"><Button name="action" value="grant" disabled={action.busy}>Cấp quyền quản lý</Button><Button name="action" variant="outline" value="revoke" disabled={action.busy}>Thu hồi quyền</Button></div>
      </Form></>}
      <details className="space-y-3 rounded-md border p-3">
        <summary className="cursor-pointer font-medium">Agent và skill chia sẻ</summary>
        {(["agent","skill"] as const).map(kind=><Form key={kind} path="/jobs/projects" action={action}>
          <input type="hidden" name="project" value={p.id}/>
          <Field label={kind==="agent"?"Agent của tôi":"Skill của tôi"}>
            <select name="resource" className={selectStyle} required>
              <option value="">Chọn {kind}</option>
              {data.resources[kind].map(resource=><option key={resource.id} value={resource.id}>{resource.name}</option>)}
            </select>
          </Field>
          <Button name="action" value={"share_"+kind} disabled={action.busy}>Chia sẻ {kind}</Button>
        </Form>)}
        {data.shares.filter(share=>share.project_id===p.id).map(share=><div key={share.kind+share.item_id} className="flex flex-wrap items-center justify-between gap-2 text-sm">
          <span className={cell}>{share.name} · {share.kind}</span>
          <Button size="sm" variant="outline" disabled={action.busy}
            onClick={()=>void action.send("/jobs/projects",{project:String(p.id),resource:share.item_id,action:"revoke_"+share.kind})}>Thu hồi</Button>
        </div>)}
      </details>
      {session?.owner&&<Form path="/jobs/projects" action={action}><input type="hidden" name="project" value={p.id}/>
        <Field label="ID chủ đề Telegram"><Input name="topic" defaultValue={p.topic??""} inputMode="numeric"/></Field><Button name="action" value="topic" variant="outline" disabled={action.busy}>Lưu chủ đề</Button>
      </Form>}
      {session?.owner&&p.native_team_id&&<Go to={"/teams/"+p.native_team_id}>Mở Agent Team liên kết</Go>}
    </Panel>)}
  </Shell>;
}

function Members() {
  const {data,error,reload}=useFadaData<{members:Member[]}>("team");
  const session=useFadaSession();
  const action=useAction(reload);
  if(!data)return <Waiting error={error}/>;
  return <Shell title="Thành viên"><Status action={action}/>
    <Panel title="Mời thành viên"><Form path="/team" action={action}>
      <Field label="Email"><Input name="email" type="email" required/></Field>
      <Field label="Vai trò"><select name="role" className={selectStyle}><option value="member">Thành viên</option><option value="lead">Lead</option></select></Field>
      <div className="flex flex-wrap gap-2">
        <Button name="action" value="invite_email" disabled={action.busy}>Gửi email mời</Button>
        <Button name="action" value="invite_link" variant="outline" disabled={action.busy}>Chỉ tạo link</Button>
      </div>
    </Form>{action.invite&&<Input aria-label="Link mời dùng một lần" readOnly value={action.invite} onFocus={event=>event.target.select()}/>}</Panel>
    <Panel title="Danh sách thành viên">{data.members.map(member=><div key={member.email} className="flex flex-wrap items-center justify-between gap-3 border-b py-3 last:border-0">
      <div className={cell}><p>{member.email}</p><p className="text-sm text-muted-foreground">{member.role==="owner"?"Owner":member.role==="lead"?"Lead":"Thành viên"}{member.locked?" · Đã khóa":""}</p></div>
      {session?.email!==member.email&&<Form path="/team" action={action}>
        <input type="hidden" name="email" value={member.email}/>
        <div className="flex flex-wrap gap-2">
          <Button disabled={action.busy} variant="outline" name="action" value={member.locked?"unlock":"lock"}>{member.locked?"Mở khóa":"Khóa tài khoản"}</Button>
          {member.role!=="owner"&&<Button disabled={action.busy} variant="outline" name="action" value={member.role==="lead"?"demote":"promote"}>{member.role==="lead"?"Chuyển thành thành viên":"Cấp quyền Lead"}</Button>}
        </div>
      </Form>}
    </div>)}</Panel>
  </Shell>;
}

function Report() {
  type Row={email:string;name:string;total:number;review:number;done:number;approved:number;overdue:number};
  const {data,error}=useFadaData<{members:Row[];posts:{id:string;title:string;permalink:string}[];pending?:{id:string;title:string;revision:number;assignee:string}[]}>("report");
  if(!data)return <Waiting error={error}/>;
  return <Shell title="Báo cáo tiến độ">
    <Panel title="Bản nộp chờ duyệt">{data.pending?.length?data.pending.map(task=><div key={task.id} className="space-y-1">
      <Go to={"/work/tasks/"+task.id}>{task.title}</Go>
      <p className="text-sm text-muted-foreground">{task.assignee} · Bản {task.revision}</p>
    </div>):<p className="text-sm text-muted-foreground">Chưa có bản nộp chờ duyệt.</p>}</Panel>
    <Panel title="Tiến độ theo thành viên"><div className="overflow-x-auto"><table className="w-full text-left text-sm">
      <thead><tr>{["Thành viên","Tổng","Chờ duyệt","Đã duyệt","Hoàn thành","Quá hạn"].map(label=><th className="px-2 py-2" key={label}>{label}</th>)}</tr></thead>
      <tbody>{data.members.map(m=><tr className="border-t" key={m.email}>
        <td className="px-2 py-3"><Go to={"/work?assignee="+encodeURIComponent(m.email)}>{m.name}</Go></td>
        {[m.total,m.review,m.approved,m.done,m.overdue].map((n,i)=><td className="px-2 py-3 tabular-nums" key={i}>{n}</td>)}
      </tr>)}</tbody>
    </table></div></Panel>
    <Panel title="Bài đã đăng">{data.posts.length?data.posts.map(post=><div key={post.id} className="flex flex-wrap gap-3"><Go to={"/work/tasks/"+post.id}>{post.title}</Go><Result text={post.permalink}/></div>):<p className="text-sm text-muted-foreground">Chưa có bài đã đăng.</p>}</Panel>
  </Shell>;
}

export function PersonalTool({category}:{category:"agents"|"skills"}) {
  const {id}=useParams();
  const location=useLocation();
  const {data,error,reload}=useFadaData<AgentData>(category+(id?"/"+id:""));
  const action=useAction(reload);
  if(!data)return <Waiting error={error}/>;
  const agents=category==="agents", title=agents?"Agent cá nhân":"Skill cá nhân";
  const item=data.items.find(x=>x.id===id);
  const path="/ai/"+category+(id?"/"+id:"");
  const task=data.task;
  const context=task?<><input type="hidden" name="task" value={task.id}/><input type="hidden" name="mode" value={task.mode}/></>:null;
  return <Shell title={title}><Status action={action}/>
    {task&&<div className="flex flex-wrap gap-2 rounded-md border p-3"><Go to={"/work/tasks/"+task.id}>{task.title}</Go><span className="text-sm text-muted-foreground">· {modeLabel[task.mode]}</span></div>}
    <div className="flex flex-wrap gap-4">{id&&<Go to={"/"+category+location.search}>Danh sách {agents?"agent":"skill"}</Go>}{agents&&<><Go to="/work/ai">Kết nối tài khoản AI</Go><Go to={"/skills"+location.search}>Skill</Go></>}</div>
    {!id&&<Panel title={task?"Dùng cho công việc này":title}>{data.items.length?data.items.map(entry=><div className={cell} key={entry.id}><Go to={"/"+category+"/"+entry.id+location.search}>{entry.name}</Go> {entry.shared&&<span className="text-xs text-muted-foreground">· Chia sẻ theo dự án</span>}</div>):<p className="text-sm text-muted-foreground">Chưa có {agents?"agent":"skill"}.</p>}</Panel>}
    {item?.shared?<p className="text-sm">{item.name} · Do Lead chia sẻ cho dự án này</p>:<Panel title={id?"Chỉnh sửa":"Tạo "+(agents?"agent":"skill")}><Form path={path} action={action}>{context}
      <Field label="Tên"><Input name="name" defaultValue={item?.name} maxLength={80} required/></Field>
      <Field label="Hướng dẫn"><Textarea name="instructions" defaultValue={item?.instructions} maxLength={agents?6000:8000} rows={5} required/></Field>
      <Button disabled={action.busy} name="action" value={id?"save":"create"}>{id?"Lưu":"Tạo "+(agents?"agent":"skill")}</Button>
    </Form></Panel>}
    {agents&&id&&<Panel title="Chạy agent"><Form path={path} action={action}>{context}
      <Field label="Skill"><select name="skill" className={selectStyle}><option value="">Không dùng skill</option>{data.skills.map(skill=><option key={skill.id} value={skill.id}>{skill.name}{skill.shared?" · Dự án":""}</option>)}</select></Field>
      <Field label="Yêu cầu cho agent"><Textarea name="request" maxLength={24000} rows={5} required={!task}/></Field>
      <Button disabled={action.busy} name="action" value="run">Chạy bằng AI của tôi</Button>
    </Form></Panel>}
    {data.output&&<Panel title="Kết quả gần nhất"><Result text={data.output}/>
      {task?.mode==="work"&&<Form path={path} action={action}>{context}<Button name="action" value="prepare" disabled={action.busy}>Đưa vào bản nháp công việc</Button></Form>}
      {task&&<Go to={"/work/tasks/"+task.id}>Về công việc</Go>}
    </Panel>}
  </Shell>;
}

function Account() {
  const session=useFadaSession();
  const {data,error,reload}=useFadaData<{name:string;email:string;hasPassword:boolean}>("account");
  const action=useAction(()=>{reload();session?.refresh();});
  if(!data)return <Waiting error={error}/>;
  return <Shell title="Tài khoản của tôi"><Status action={action}/>
    <Panel title="Hồ sơ"><p className={cell}>{data.email}</p><Form path="/account" action={action}>
      <Field label="Tên hiển thị"><Input name="name" defaultValue={data.name} maxLength={100} required/></Field><Button name="action" value="profile" disabled={action.busy}>Lưu hồ sơ</Button>
    </Form></Panel>
    <Panel title={data.hasPassword?"Đổi mật khẩu":"Tạo mật khẩu"}><Form path="/account" action={action}>
      {data.hasPassword&&<Field label="Mật khẩu hiện tại"><Input name="current" type="password" autoComplete="current-password" required/></Field>}
      <Field label="Mật khẩu mới"><Input name="new" type="password" autoComplete="new-password" minLength={12} maxLength={256} required/></Field>
      <Field label="Nhập lại mật khẩu mới"><Input name="confirm" type="password" autoComplete="new-password" minLength={12} maxLength={256} required/></Field>
      <Button name="action" value="password" disabled={action.busy}>Lưu mật khẩu</Button>
    </Form></Panel>
    <Panel title="Phiên đăng nhập"><div className="flex flex-wrap gap-2">
      <Button variant="outline" disabled={action.busy} onClick={()=>void action.send("/account",{action:"logout"})}>Đăng xuất</Button>
      <Button variant="outline" disabled={action.busy} onClick={()=>void action.send("/account",{action:"logout_all"})}>Đăng xuất mọi thiết bị</Button>
    </div></Panel>
  </Shell>;
}

function Connection() {
  const {data,error,reload}=useFadaData<{provider?:string;model?:string;notes?:string;display_name?:string;cleanupPending?:boolean}>("connection");
  const action=useAction(reload);
  const outcome=new URLSearchParams(useLocation().search).get("connection");
  if(!data)return <Waiting error={error}/>;
  return <Shell title="Tài khoản AI cá nhân"><Status action={action}/>
    {outcome&&<p role="status">{outcome==="ok"?"Đã xác nhận kết nối.":outcome==="pending"?"Đã lưu kết nối. Đang thu hồi khóa AI cũ.":"Chưa kết nối được. Hãy thử lại."}</p>}
    <Panel title="Nhà cung cấp"><p>{data.provider==="openrouter"?"Đã lưu kết nối OpenRouter":data.provider==="openai"?"Đã lưu cấu hình OpenAI API":"Chưa kết nối"}</p>
      {data.cleanupPending&&<p role="status">Kết nối cũ đã bị chặn. GoClaw đang dọn tài nguyên của khóa cũ.</p>}
      <Button disabled={action.busy} onClick={()=>void action.send("/ai",{action:"openrouter"})}>Đăng nhập bằng OpenRouter</Button>
      <Form path="/ai" action={action}><input type="hidden" name="action" value={data.provider==="openrouter"?"settings":"save"}/>
        {data.provider!=="openrouter"&&<Field label="Khóa OpenAI API"><Input type="password" name="key" autoComplete="off"/></Field>}
        <Field label="Tên hiển thị"><Input name="display_name" defaultValue={data.display_name??"Model cá nhân"} maxLength={120}/></Field>
        <Field label="Mô hình"><Input name="model" defaultValue={data.model??"gpt-4.1-mini"} required/></Field>
        <Field label="Ghi chú cá nhân"><Textarea name="notes" maxLength={6000} defaultValue={data.notes}/></Field>
        <Button disabled={action.busy}>Lưu cấu hình</Button>
      </Form>
      {data.provider&&<Button variant="outline" disabled={action.busy} onClick={()=>void action.send("/ai",{action:"disconnect"})}>Ngắt kết nối</Button>}
    </Panel>
  </Shell>;
}

function ChannelForm({data,action,path,task,service}:{data:Channel;action:FormAction;path:string;task?:string;service?:string}) {
  return <Form path={path} action={action}>
    {task&&<input type="hidden" name="task" value={task}/>}
    {service&&<input type="hidden" name="service" value={service}/>}
    <Field label="Page access token"><Input name="token" type="password" autoComplete="off" required/></Field>
    <Field label="Page ID"><Input name="page" defaultValue={data.page_id} inputMode="numeric" required/></Field>
    <Field label="Phiên bản Graph API"><Input name="version" defaultValue={data.version??"v27.0"} required/></Field>
    <Button disabled={action.busy} name="action" value="connect">Kiểm tra và kết nối Trang</Button>
  </Form>;
}

function ChannelPage() {
  const {data,error,reload}=useFadaData<Channel>("channel");
  const action=useAction(reload);
  const task=new URLSearchParams(useLocation().search).get("task")??undefined;
  if(!data)return <Waiting error={error}/>;
  return <Shell title="Kênh đăng bài của tôi"><Status action={action}/>{task&&<Go to={"/work/tasks/"+task}>Về công việc</Go>}
    <Panel title="Facebook Page"><p>{data.label??"Chưa kết nối"}</p><ChannelForm data={data} action={action} path="/ai/channel" task={task}/>
      {data.page_id&&<Button variant="outline" disabled={action.busy} onClick={()=>void action.send("/ai/channel",{action:"disconnect",task:task??""})}>Ngắt kết nối</Button>}
    </Panel>
  </Shell>;
}

function Integrations() {
  type Reminder={reference:string;job_id:string;channel:string;chat:string;topic:number;created:number};
  const {data,error,reload}=useFadaData<{telegram:{channel?:string;chat?:string};facebook:Channel;reminders:Reminder[]}>("integrations");
  const action=useAction(reload);
  if(!data)return <Waiting error={error}/>;
  return <Shell title="Tích hợp doanh nghiệp"><Status action={action}/>
    <Panel title="Nhắc hẹn Telegram">
      <Go to="/channels?view=gateway">Mở cấu hình Channel</Go>
      <p className="text-sm text-muted-foreground">Gắn bot Telegram do Fada tạo với agent Quản lý Fada, rồi chọn nhóm nhận lời nhắc dưới đây.</p>
      <Form path="/integrations" action={action}><input type="hidden" name="service" value="native_reminders"/>
        <Field label="Tên channel Telegram"><Input name="channel" defaultValue={data.telegram.channel} required/></Field>
        <Field label="ID nhóm Telegram"><Input name="chat" defaultValue={data.telegram.chat} required/></Field>
        <Button disabled={action.busy}>Lưu nơi nhận nhắc hẹn</Button>
      </Form>
      {data.telegram.channel&&<Button variant="outline" disabled={action.busy} onClick={()=>void action.send("/integrations",{service:"native_reminders_off"})}>Tạm dừng nhắc hẹn</Button>}
      <h3 className="font-medium">Đối soát tin nhắc</h3>
      <p className="text-sm text-muted-foreground">Tìm mã đối soát trong nhóm Telegram. Nếu thấy tin, nhập số cuối của liên kết tin nhắn để xác nhận. Nếu chưa thấy, kiểm tra hoạt động của channel trước khi gửi tay.</p>
      {data.reminders?.length?data.reminders.map(reminder=><div className="space-y-2 rounded-md border p-3" key={reminder.reference}>
        <p className="text-sm break-words">{reminder.reference} · {reminder.channel} · {reminder.chat}{reminder.topic?(" · Chủ đề "+reminder.topic):""} · {new Date(reminder.created*1000).toLocaleString("vi-VN",{timeZone:"Asia/Ho_Chi_Minh"})}</p>
        <Go to={"/work/tasks/"+reminder.job_id}>Mở công việc</Go>
        <Form path="/integrations" action={action}>
          <input type="hidden" name="service" value="native_reminder_confirm"/>
          <input type="hidden" name="reference" value={reminder.reference}/>
          <Field label="ID tin nhắn Telegram"><Input name="message_id" inputMode="numeric" autoComplete="off" pattern="[1-9][0-9]{0,15}" required/></Field>
          <Button variant="outline" disabled={action.busy}>Xác nhận đã thấy tin</Button>
        </Form>
      </div>):<p className="text-sm text-muted-foreground">Chưa có tin cần đối soát.</p>}
    </Panel>
    <Panel title="Facebook Page của Fada"><p>{data.facebook.label??"Chưa kết nối"}</p><ChannelForm data={data.facebook} action={action} path="/integrations" service="facebook"/></Panel>
  </Shell>;
}

function CompanyChat() {
  const {sessionKey:id}=useParams();
  type Chat = {threads:{id:string;title:string}[];agents:{id:string;name:string}[];connected:boolean;
    thread?:{id:string;title:string;agent_id:string;version:number};turns?:{message:string;answer:string}[]};
  const {data,error,reload}=useFadaData<Chat>(id?"chat/"+id:"chat");
  const action=useAction(reload);
  if(!data)return <Waiting error={error}/>;
  const canSend=data.connected && (data.thread?data.agents.some(agent=>agent.id===data.thread?.agent_id):data.agents.length>0);
  return <Shell title="Trò chuyện">
    <Status action={action}/>
    <div className="grid min-w-0 gap-4 md:grid-cols-[minmax(12rem,1fr)_minmax(0,3fr)]">
      <Panel title="Lịch sử của tôi">
        <Go to="/chat">Cuộc trò chuyện mới</Go>
        {data.threads.map(thread=><div className={cell} key={thread.id}><Go to={"/chat/"+thread.id}>{thread.title}</Go></div>)}
      </Panel>
      <Panel title={data.thread?.title??"Cuộc trò chuyện mới"}>
        {data.turns?.map((turn,index)=><div className="space-y-2 rounded-md border p-3" key={index}>
          <strong>Bạn</strong><Result text={turn.message}/><strong>Agent</strong><Result text={turn.answer}/>
        </div>)}
        {!data.connected&&<Go to="/work/ai">Kết nối model cá nhân</Go>}
        {data.connected&&!canSend&&<Go to="/agents">Tạo hoặc chọn agent cá nhân</Go>}
        {canSend&&<Form key={data.thread?.version??0} path="/ai/chat" action={action}>
          {id?<input type="hidden" name="chat" value={id}/>:<Field label="Agent">
            <select className={selectStyle} name="agent" required>{data.agents.map(agent=><option key={agent.id} value={agent.id}>{agent.name}</option>)}</select>
          </Field>}
          <Field label="Tin nhắn"><Textarea name="message" rows={3} maxLength={12000} required/></Field>
          <Button disabled={action.busy}>{action.busy?"Đang xử lý…":"Gửi"}</Button>
        </Form>}
      </Panel>
    </div>
  </Shell>;
}

function Knowledge({kind}:{kind:"memory"|"vault"}) {
  const {search}=useLocation();
  const params=new URLSearchParams(search);
  const requested=params.get("item")??"";
  const selected=/^[a-f0-9]{32}$/.test(requested)?requested:"";
  const base="/"+kind;
  type Entry={id:string;title:string;content:string;scope:string;project_id?:number;editable:boolean};
  const {data,error,reload}=useFadaData<{items:Entry[];projects:Project[];company:boolean}>(kind+(selected?"/"+selected:""));
  const action=useAction(reload);
  if(!data)return <Waiting error={error}/>;
  const item=selected?data.items[0]:undefined;
  const label=kind==="memory"?"Bộ nhớ cá nhân":"Vault";
  const scopes:Record<string,string>={private:"Cá nhân",company:"Công ty",project:"Dự án"};
  return <Shell title={label}><Status action={action}/>
    {selected?<Go to={base}>← Về {label}</Go>:<form action={base} className="flex flex-wrap items-end gap-2">
      <Field label="Tìm theo tiêu đề hoặc nội dung"><Input name="q" defaultValue={params.get("q")??""} maxLength={100}/></Field>
      <Button variant="outline">Tìm</Button>
    </form>}
    {item&&<Panel title={item.title}><p className="text-sm text-muted-foreground">{scopes[item.scope]}</p><Result text={item.content}/></Panel>}
    {!selected&&<Panel title={kind==="memory"?"Ghi chú của tôi":"Tài liệu có quyền truy cập"}>
      {data.items.length?data.items.map(entry=><div key={entry.id} className="space-y-1 border-b pb-2 last:border-0">
        <Go to={base+"?item="+entry.id}>{entry.title}</Go>
        <p className={cell+" text-sm text-muted-foreground"}>{scopes[entry.scope]} · {entry.content}</p>
      </div>):<p className="text-sm text-muted-foreground">Chưa có nội dung.</p>}
    </Panel>}
    {(!item||item.editable)&&<Panel title={item?"Chỉnh sửa":kind==="memory"?"Thêm ghi chú":"Thêm tài liệu"}>
      <Form path={"/ai/"+kind+(selected?"/"+selected:"")} action={action} key={selected}>
        <Field label="Tiêu đề"><Input name="title" defaultValue={item?.title} maxLength={140} required/></Field>
        <Field label="Nội dung"><Textarea name="content" defaultValue={item?.content} maxLength={16000} rows={6} required/></Field>
        {item?<><input type="hidden" name="scope" value={item.scope}/>{item.project_id&&<input type="hidden" name="project" value={item.project_id}/>}</>
        :kind==="vault"&&(data.company||data.projects.length>0)&&<div className="grid gap-3 sm:grid-cols-2">
          <Field label="Phạm vi"><select className={selectStyle} name="scope"><option value="private">Cá nhân</option>
            {data.company&&<option value="company">Công ty</option>}{data.projects.length>0&&<option value="project">Dự án</option>}
          </select></Field>
          {data.projects.length>0&&<Field label="Dự án khi chia sẻ theo dự án"><select className={selectStyle} name="project">
            <option value="">Chọn dự án</option>{data.projects.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}
          </select></Field>}
        </div>}
        <Button disabled={action.busy}>Lưu</Button>
      </Form>
    </Panel>}
  </Shell>;
}

function WorkspaceTeams() {
  const {id}=useParams();
  type Teams={projects?:{id:string;name:string}[];project?:string;tasks?:{id:string;title:string;status:string;due:string}[]};
  const {data,error}=useFadaData<Teams>(id?"teams/"+id:"teams");
  if(!data)return <Waiting error={error}/>;
  return <Shell title={data.project??"Teams"}>
    {id&&<Go to="/teams">← Teams</Go>}
    {id?<Panel title="Công việc dự án">{data.tasks?.length?data.tasks.map(task=><div key={task.id} className="flex flex-wrap justify-between gap-2">
      <Go to={"/work/tasks/"+task.id}>{task.title}</Go><span className="text-sm text-muted-foreground">{task.status} · {task.due}</span>
    </div>):<p className="text-sm text-muted-foreground">Chưa có công việc được cấp quyền.</p>}</Panel>
    :<Panel title="Dự án của tôi">{data.projects?.length?data.projects.map(project=><div key={project.id}><Go to={"/teams/"+project.id}>{project.name}</Go></div>)
      :<p className="text-sm text-muted-foreground">Chưa có dự án được cấp quyền.</p>}</Panel>}
  </Shell>;
}

const pages={board:Board,task:Task,chat:CompanyChat,teams:WorkspaceTeams,projects:Projects,members:Members,report:Report,account:Account,ai:Connection,channel:ChannelPage,integrations:Integrations};
export function FadaPage({section}:{section?:string}) {
  const params=useParams();
  const page=section??params.section??"board";
  if(page==="memory"||page==="vault")return <Knowledge kind={page} key={page}/>;
  if(page==="agents"||page==="skills")return <PersonalTool category={page} key={page}/>;
  if(page==="task"&&params.id)return <Task id={params.id} key={params.id}/>;
  if(page==="task"||!Object.prototype.hasOwnProperty.call(pages,page))return <Waiting error="Không tìm thấy mục này."/>;
  const Component=pages[page as Exclude<keyof typeof pages,"task">];
  return <Component/>;
}

function Board() {
  const session=useFadaSession();
  const {data,error,reload}=useFadaData<BoardData>("board");
  const action=useAction(reload);
  const [filter,setFilter]=useState("");
  const url=useLocation();
  if(!data)return <Waiting error={error}/>;
  const owner=new URLSearchParams(url.search).get("assignee");
  const visible=data.tasks.filter(item=>!owner||item.assignee===owner);
  const canAssign=data.projects.length>0;
  const manager=Boolean(session?.lead||canAssign);
  const filters=[
    {label:"Quá hạn",key:"overdue",matches:(job:Work)=>job.timing==="overdue"},
    {label:"Chờ duyệt",key:"review",matches:(job:Work)=>job.status==="Chờ duyệt"&&(!manager||job.managed)},
    {label:"Sắp đến hạn",key:"today",matches:(job:Work)=>job.timing==="today"},
  ];
  const tasks=visible.filter(job=>filters.find(item=>item.key===filter)?.matches(job)??true);
  function taskLink(job:Work) {
    return <Link key={job.id} to={"/work/tasks/"+job.id} className={cell+" block rounded-lg border bg-muted/40 p-3 hover:bg-muted"}>
      <strong>{job.title}</strong>
      <p className="text-xs text-muted-foreground">{job.due} · {job.project}{manager&&" · "+job.owner}</p>
      {job.timing==="overdue"&&<span className="text-xs font-medium text-destructive">Quá hạn</span>}
    </Link>;
  }
  return <Shell title={manager?"Bảng công việc":"Việc của tôi"}>
    <Status action={action}/>
    <div className="grid grid-cols-3 gap-2">
      {filters.map(({label,key,matches})=>
        <Button key={key} variant={filter===key?"default":"outline"} className="h-auto min-w-0 whitespace-normal px-2 text-center"
          onClick={()=>setFilter(filter===key?"":key)} aria-pressed={filter===key}>
          {label} · {visible.filter(matches).length}
        </Button>)}
    </div>
    {manager&&!filter&&<div className="grid gap-3 md:grid-cols-2">{filters.slice(0,2).map(({key,label,matches})=>{
      const urgent=visible.filter(matches);
      return <Panel key={key} title={label}>
        {urgent.length?urgent.slice(0,3).map(taskLink):<p className="text-sm text-muted-foreground">Không có việc {label.toLowerCase()}.</p>}
        {urgent.length>3&&<Button variant="link" onClick={()=>setFilter(key)}>Xem tất cả {urgent.length} việc</Button>}
      </Panel>;
    })}</div>}
    {canAssign && <details className="rounded-xl border bg-card p-4"><summary className="cursor-pointer font-medium">Tạo và giao việc</summary>
      <div className="pt-4"><Form path="/jobs" action={action}>
        <Field label="Tên công việc"><Input name="title" maxLength={160} required/></Field>
        <Field label="Brief và yêu cầu bàn giao"><Textarea name="brief" required/></Field>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Dự án"><select name="project" className={selectStyle}>{data.projects.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}</select></Field>
          <Field label="Người phụ trách"><select name="assignee" className={selectStyle} required><option value="">Chọn thành viên</option>{data.people.map(p=><option value={p.email} key={p.email}>{p.name??p.email}</option>)}</select></Field>
          <Field label="Hạn tại Việt Nam"><Input name="due" type="datetime-local" required/></Field>
          <Field label="Ưu tiên"><select name="priority" className={selectStyle}><option>Bình thường</option><option>Cao</option></select></Field>
        </div>
        <label className="flex gap-2 text-sm"><input type="checkbox" name="requires_publish" value="yes"/>Cần đăng Facebook sau khi duyệt</label>
        <Button disabled={action.busy||!data.people.length}>Giao việc</Button>
      </Form></div>
    </details>}
    <div className="grid gap-3 lg:grid-cols-2">{data.states.filter(state=>tasks.some(j=>j.status===state)).map(state=><Panel key={state} title={state}>
      {tasks.filter(job=>job.status===state).map(taskLink)}
    </Panel>)}</div>
    {!tasks.length&&<Panel title="Chưa có công việc trong nhóm này">{filter&&<Button variant="outline" onClick={()=>setFilter("")}>Xem tất cả</Button>}</Panel>}
  </Shell>;
}

function TaskAgent({id,tools,action,draftBeforeOAuth}:{id:string;tools:NonNullable<JobData["tools"]>;action:FormAction;draftBeforeOAuth:Fields}) {
  const [chosen,setChosen]=useState("");
  const selected=tools.agents.some(agent=>agent.id===chosen)?chosen:tools.agents[0]?.id;
  if(!tools.connected)return <details className="rounded-md border p-3">
    <summary className="cursor-pointer font-medium">Kết nối model để dùng agent</summary>
    <div className="space-y-3 pt-3">
      <Button type="button" variant="outline" disabled={action.busy}
        onClick={()=>void action.send("/ai",{action:"openrouter",task:id,...draftBeforeOAuth})}>Đăng nhập bằng OpenRouter</Button>
      <Form path="/ai" action={action}>
        <input type="hidden" name="task" value={id}/>
        <input type="hidden" name="action" value="save"/>
        <Field label="Khóa OpenAI API"><Input name="key" type="password" autoComplete="off" required/></Field>
        <Field label="Mô hình"><Input name="model" defaultValue="gpt-4.1-mini" required/></Field>
        <Button disabled={action.busy}>Lưu kết nối</Button>
      </Form>
    </div>
  </details>;
  if(!selected)return <Go to={"/agents?task="+id+"&mode=work"}>Tạo agent cho công việc</Go>;
  return <Form path={"/ai/agents/"+selected} action={action}>
    <input type="hidden" name="task" value={id}/>
    <input type="hidden" name="mode" value="work"/>
    <input type="hidden" name="inline" value="yes"/>
    <Field label="Agent"><select className={selectStyle} value={selected} onChange={event=>setChosen(event.target.value)}>
      {tools.agents.map(agent=><option key={agent.id} value={agent.id}>{agent.name}{agent.shared?" · Dự án":""}</option>)}
    </select></Field>
    <Field label="Skill"><select className={selectStyle} name="skill">
      <option value="">Không dùng skill</option>
      {tools.skills.map(skill=><option key={skill.id} value={skill.id}>{skill.name}{skill.shared?" · Dự án":""}</option>)}
    </select></Field>
    <Field label="Yêu cầu thêm cho agent"><Textarea name="request" maxLength={24000} rows={2}/></Field>
    <div className="flex flex-wrap items-center gap-3">
      <Button name="action" value="run" disabled={action.busy}>{action.busy?"Đang xử lý…":"Chạy agent"}</Button>
      <Go to={"/agents?task="+id+"&mode=work"}>Quản lý agent</Go>
    </div>
  </Form>;
}

type WorkResource = Pick<Item,"id"|"name"|"shared"> & {editable?:boolean;instructions?:string};
type WorkCatalog = {items: WorkResource[]};

function EditWorkResource({category,resource,reload}:{category:"agents"|"skills";resource:string;reload:()=>void}) {
  const {data,error}=useFadaData<WorkResource>("work/"+category+"?resource="+encodeURIComponent(resource),false);
  const action=useAction(reload);
  if(!data)return <Waiting error={error}/>;
  return <>
    <Form path={"/ai/work/"+category} action={action}>
      <input type="hidden" name="resource" value={resource}/>
      <Field label="Tên"><Input name="name" defaultValue={data.name} maxLength={80} required/></Field>
      <Field label="Chỉ dẫn"><Textarea name="instructions" defaultValue={data.instructions} maxLength={12000} required/></Field>
      <Button disabled={action.busy}>Lưu thay đổi</Button>
    </Form>
    <Status action={action}/>
  </>;
}

function CreateWorkResource({category,action}:{category:"agents"|"skills";action:FormAction}) {
  const label=category==="agents"?"Agent":"Skill";
  return <details className="rounded-md border p-3">
    <summary className="cursor-pointer font-medium">Tạo {label} GoClaw</summary>
    <div className="pt-3"><Form path={"/ai/work/"+category} action={action}>
      <Field label={"Tên "+label}><Input name="name" maxLength={80} required/></Field>
      <Field label={"Chỉ dẫn "+label}><Textarea name="instructions" maxLength={12000} required/></Field>
      <Button disabled={action.busy}>Lưu {label}</Button>
    </Form></div>
    <Status action={action}/>
  </details>;
}

export function GoClawWorkResources({category}:{category:"agents"|"skills"}) {
  const {data,error,reload}=useFadaData<WorkCatalog>("work/"+category,false);
  const [editing,setEditing]=useState("");
  const action=useAction(reload);
  const title=category==="agents"?"Agent":"Skill";
  return <Shell title={title}>
    <CreateWorkResource category={category} action={action}/>
    {data?<div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
      {data.items.map(item=><Panel key={item.id} title={item.name}>
        {item.shared&&<span className="text-sm text-muted-foreground">Được chia sẻ</span>}
        {item.editable&&<Button type="button" variant="outline" onClick={()=>setEditing(editing===item.id?"":item.id)}>
          {editing===item.id?"Đóng":"Chỉnh sửa"}
        </Button>}
        {editing===item.id&&<EditWorkResource category={category} resource={item.id} reload={reload}/>}
      </Panel>)}
    </div>:<Waiting error={error}/>}
  </Shell>;
}

function NativeTaskAgent({id,mode,action}:{id:string;mode:"work"|"review"|"publish";action:FormAction}) {
  const [chosen,setChosen]=useState("");
  const scope="?task="+encodeURIComponent(id)+"&mode="+mode;
  const agents=useFadaData<WorkCatalog>("work/agents"+scope,false);
  const selected=agents.data?.items.some(agent=>agent.id===chosen)?chosen:agents.data?.items[0]?.id;
  const skills=useFadaData<WorkCatalog>("work/skills"+scope+(selected?"&agent="+encodeURIComponent(selected):""),false);
  const create=useAction(()=>{agents.reload();skills.reload();});
  return <div className="space-y-3">
    {selected&&<Form key={selected} path={"/job/"+id+"/run-goclaw"} action={action}>
      <input type="hidden" name="mode" value={mode}/>
      <Field label="Agent GoClaw"><select name="agent" className={selectStyle} value={selected} onChange={event=>setChosen(event.target.value)}>
        {agents.data?.items.map(agent=><option key={agent.id} value={agent.id}>{agent.name}</option>)}
      </select></Field>
      <Field label="Skill GoClaw"><select name="skill" className={selectStyle}>
        <option value="">Không dùng skill</option>
        {skills.data?.items.map(skill=><option key={skill.id} value={skill.id}>{skill.name}</option>)}
      </select></Field>
      <Field label="Yêu cầu thêm"><Textarea name="request" maxLength={12000} rows={2}/></Field>
      <Button disabled={action.busy}>{action.busy?"Đang chạy…":mode==="work"?"Chạy Agent GoClaw":"Rà soát bằng GoClaw"}</Button>
    </Form>}
    {(agents.error||skills.error)&&<p role="status">{agents.error||skills.error}</p>}
    <CreateWorkResource category="agents" action={create}/>
    <CreateWorkResource category="skills" action={create}/>
  </div>;
}

export function Task({id,embedded=false}:{id:string;embedded?:boolean}) {
  const {data:j,error,reload}=useFadaData<JobData>("job/"+id);
  const action=useAction(reload,"/work/tasks/"+id);
  const [draft,setDraft]=useState<string|null>(null);
  if(!j)return <Waiting error={error}/>;
  const path="/job/"+id;
  const control=j.managed && j.revision>0, write=j.assigned && j.editable;
  const draftVersion={revision:String(j.revision),assignment_version:String(j.assignmentVersion)};
  const draftBeforeOAuth:Fields=draft===null?{}:{save_draft:"yes",draft,...draftVersion};
  const detail=<>
    {!embedded&&<Go to="/work">{j.managed?"← Bảng công việc":"← Việc của tôi"}</Go>}
    <div className="flex flex-wrap gap-2 text-sm"><strong>{j.status}</strong><span>{j.project} · {j.due}</span></div>
    <Status action={action}/>
    <Panel title="Brief và tài liệu">
      <Result text={j.brief}/>
      <a href={path+"/download"} className="text-primary underline">Tải brief và tài liệu</a>
      {j.files.map(f=><a key={f.id} href={"/attachment/"+f.id} className="block text-primary underline">{f.name}</a>)}
      {(j.managed||write)&&<label className="block text-sm">{j.managed?"Thêm tài liệu":"Đính kèm tệp bàn giao"}<Input type="file" disabled={action.busy} onChange={async event=>{
        const file=event.currentTarget.files?.[0];if(!file)return;
        const response=await fetch(path+"/attachments",{method:"POST",headers:{"X-Fada-Filename":encodeURIComponent(file.name)},body:file});
        if(response.ok)reload();else window.alert("Chưa tải được tệp. Giới hạn 4 MB mỗi tệp.");
      }}/></label>}
    </Panel>
    {write&&j.status!=="Đang làm"&&<Button disabled={action.busy} onClick={()=>void action.send(path,{decision:"start"})}>Nhận việc</Button>}
    <div className="grid min-w-0 gap-4 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
      <Panel title="Kết quả và nhận xét">
        {!!j.result&&<Result text={j.result}/>}
        {j.reviews.map((note,index)=><div key={index} className="rounded-md border p-3"><strong>{note.event}</strong><Result text={note.note}/></div>)}
        {write&&<Form path={path} action={action}>
          <input type="hidden" name="revision" value={draftVersion.revision}/>
          <input type="hidden" name="assignment_version" value={draftVersion.assignment_version}/>
          <Field label="Kết quả hoặc link bàn giao"><Textarea name="draft" value={draft??j.draft} onChange={event=>setDraft(event.target.value)} rows={5} required/></Field>
          <div className="flex flex-wrap gap-2">
            <Button disabled={action.busy}>Nộp kết quả</Button>
            <Button disabled={action.busy} name="decision" value="save-draft" variant="outline" formNoValidate>Lưu nháp</Button>
          </div>
        </Form>}
        {control&&<Form path={path} action={action}>
          <input type="hidden" name="revision" value={j.revision}/>
          <Field label="Nhận xét"><Textarea name="note" maxLength={800}/></Field>
          {j.status==="Chờ duyệt"&&<details open={j.requiresPublish} className="rounded border p-3"><summary>Thiết lập đăng Facebook</summary>
            {!j.requiresPublish&&<label className="block py-2"><input type="checkbox" name="requires_publish" value="yes"/> Giao nhân viên đăng</label>}
            <Field label="Page ID được phép đăng"><Input name="approved_page" defaultValue={j.channel?.page_id}/></Field>
            <Field label="Tệp đã duyệt"><select className={selectStyle} name="approved_asset"><option value="">Chỉ văn bản</option>{j.files.filter(f=>f.media).map(f=><option key={f.id} value={f.id}>{f.name}</option>)}</select></Field>
          </details>}
          <div className="flex flex-wrap gap-2">
            <Button name="decision" value="comment" variant="outline" disabled={action.busy}>Lưu nhận xét</Button>
            {j.status==="Chờ duyệt"&&<><Button name="decision" value="approve" disabled={action.busy}>Duyệt kết quả</Button><Button name="decision" value="changes" variant="outline" disabled={action.busy}>Yêu cầu sửa</Button></>}
            {j.status==="Đã duyệt"&&!j.requiresPublish&&<Button name="decision" value="complete" disabled={action.busy}>Hoàn thành</Button>}
          </div>
        </Form>}
        {j.ai&&!write&&<details className="rounded border p-3"><summary>Kết quả agent của bạn</summary><Result text={j.ai}/></details>}
        {j.receipt?.permalink&&<Result text={j.receipt.permalink}/>}
      </Panel>
      <div className="space-y-4">
        {write&&<Panel title="Hỗ trợ bằng AI">
          {j.tools&&(j.tools.native&&j.tools.connected
            ?<NativeTaskAgent id={id} mode="work" action={action}/>
            :<TaskAgent id={id} tools={j.tools} action={action} draftBeforeOAuth={draftBeforeOAuth}/>)}
          {j.ai&&<div className="space-y-2 rounded-md border p-3">
            <h3 className="font-medium">Kết quả agent gần nhất</h3>
            <Result text={j.ai}/>
            <Button variant="outline" onClick={()=>setDraft(current=>[current??j.draft,j.ai].filter(Boolean).join("\n\n"))}>Thêm vào ô nộp bài</Button>
          </div>}
          <details className="rounded-md border p-3"><summary className="cursor-pointer">Báo bị chặn</summary>
            <div className="pt-3"><Form path={path} action={action}><Field label="Lý do bị chặn"><Input name="note" required/></Field><Button name="decision" value="block" variant="outline" disabled={action.busy}>Lưu lý do</Button></Form></div>
          </details>
        </Panel>}
        {j.mode==="review"&&<Panel title="Kiểm tra bản nộp">{j.tools?.native
          ?j.tools.connected?<NativeTaskAgent id={id} mode="review" action={action}/>:<Go to="/work/ai">Kết nối model để rà soát</Go>
          :<Go to={"/agents?task="+id+"&mode=review"}>Kiểm tra bằng agent của tôi</Go>}</Panel>}
        {j.mode==="publish"&&j.approval&&<Panel title="Đăng bản đã duyệt">
          <p>Facebook Page · {j.approval.page_id}</p>
          <div className="flex flex-wrap gap-3"><Go to={"/channels?task="+id}>Kết nối Facebook Page</Go>
          {!j.tools?.native&&<Go to={"/agents?task="+id+"&mode=publish"}>Chuẩn bị đăng bằng agent</Go>}</div>
          {j.tools?.native&&(j.tools.connected?<NativeTaskAgent id={id} mode="publish" action={action}/>:<Go to="/work/ai">Kết nối model để rà soát</Go>)}
          {j.channel?.page_id===j.approval.page_id&&j.ai&&<Button disabled={action.busy} onClick={()=>void action.send(path+"/publish",{revision:String(j.revision),page_id:j.approval!.page_id})}>Xác nhận đăng</Button>}
        </Panel>}
      </div>
    </div>
  </>;
  return embedded?<div className="min-w-0 space-y-4 overflow-y-auto pr-1">{detail}</div>:<Shell title={j.title}>{detail}</Shell>;
}

