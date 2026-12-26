import { useEffect, useId, useRef, useState } from "react";
import { BookOpen, Check, ChevronDown, Copy, List } from "lucide-react";
import { Button, SelectMenu } from "../../shared/ui";
import { httpClient } from "../../platform/http/HttpClient";
import styles from "./EpisodeStudio.module.css";
import ui from "./EpisodeTemplates.module.css";

interface Template {
  id: string;
  title: string;
  version: string;
  purpose: string;
  inputs: string;
  body: string;
  delivery: string;
}
const groups = [
  ["创作与统筹", 0, 4],
  ["美术与资产", 4, 8],
  ["镜头与声音", 8, 12],
  ["生成与检查", 12, 18],
  ["补全与调度", 18, 22],
] as const;

export function EpisodeTemplates({ expanded = false }: { expanded?: boolean } = {}) {
  const [opened, setOpened] = useState(false);
  if (expanded) return <TemplateLibrary />;
  return <details className={styles.disclosure} onToggle={event => {
    if (event.currentTarget.open) setOpened(true);
  }}>
    <summary>
      <span className={styles.summaryLead}>
        <BookOpen size={14} aria-hidden />内置提示词 · 22 套
      </span>
      <ChevronDown size={14} className={styles.chevron} aria-hidden />
    </summary>
    {opened && <TemplateLibrary embedded />}
  </details>;
}

function TemplateLibrary({ embedded = false }: { embedded?: boolean }) {
  const [templates, setTemplates] = useState<Template[]>([]);
  const [canManage, setCanManage] = useState(false);
  const [editing, setEditing] = useState(false);
  const [selected, setSelected] = useState("01");
  const [indexOpen, setIndexOpen] = useState(false);
  const [failed, setFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  const indexId = useId();
  const indexButton = useRef<HTMLButtonElement>(null);
  const reader = useRef<HTMLElement>(null);
  const current = templates.find(t => t.id === selected) ?? templates[0];

  useEffect(() => {
    let active = true;
    httpClient.json<{ templates: Template[]; can_manage: boolean }>("/api/episode-templates", { method: "GET" })
      .then(data => {
        if (!active) return;
        if (!data.templates?.length) throw new Error();
        setTemplates(data.templates);
        setCanManage(data.can_manage === true);
      })
      .catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [retry]);

  if (failed) return <div className={styles.alert} role="alert">
    提示词暂时无法读取。
    <Button type="button" onClick={() => { setFailed(false); setRetry(n => n + 1); }}>重试</Button>
  </div>;
  if (!current) return <progress className={styles.progress} aria-label="读取提示词" />;

  function choose(id: string) {
    setSelected(id);
    setIndexOpen(false);
    if (reader.current) reader.current.scrollTop = 0;
    if (indexButton.current?.offsetWidth) indexButton.current.focus();
  }

  return <div className={ui.library} data-embedded={embedded}>
    <div className={ui.layout}>
      <button type="button" className={ui.toggle} ref={indexButton} aria-expanded={indexOpen}
        aria-controls={indexId} disabled={editing} onClick={() => setIndexOpen(open => !open)}>
        <List size={16} aria-hidden />提示词目录 · {templates.length} 套
        <ChevronDown size={16} aria-hidden />
      </button>
      <nav className={ui.directory} id={indexId} data-open={indexOpen} aria-label="提示词目录">
        {groups.map(([name, start, end]) => {
          const items = templates.slice(start, end);
          return items.length > 0 && <section key={name}>
            <h3>{name}</h3>
            {items.map(t => <button key={t.id} type="button" disabled={editing}
              aria-current={t.id === current.id ? "true" : undefined} onClick={() => choose(t.id)}>
              <span>{t.id}</span> {t.title}
            </button>)}
          </section>;
        })}
      </nav>

      <article ref={reader} className={ui.reader} aria-label={current.title}>
        <header className={ui.heading}>
          <div className={ui.name}>
            <h2 aria-live="polite">{current.title}</h2>
            <span className={ui.version}>v{current.version}</span>
          </div>
          <div className={ui.actions}>
            {canManage && !editing && <Button type="button" variant="ghost" onClick={() => {
              setIndexOpen(false); setEditing(true);
            }}>管理版本</Button>}
            {!editing && <CopyPrompt key={current.id} body={current.body} />}
          </div>
        </header>
        {canManage && editing ? <TemplateEditor current={current}
          close={() => setEditing(false)}
          update={next => setTemplates(items => items.map(item => item.id === next.id ? next : item))} /> :
          <div key={current.id} className={ui.content}>
            <dl className={ui.meta}>
              <dt>适用范围</dt><dd>{current.purpose}</dd>
              <dt>所需资料</dt><dd>{current.inputs}</dd>
            </dl>
            <section>
              <h3>提示词正文</h3>
              <p>{current.body}</p>
            </section>
            <section>
              <h3>交付要求</h3>
              <p>{current.delivery}</p>
            </section>
            <small className={styles.helpText}>新批次沿用创建时的版本。单集提示词可在画布或分镜工作台修改。</small>
          </div>}
      </article>
    </div>
  </div>;
}

function CopyPrompt({ body }: { body: string }) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  useEffect(() => {
    if (state === "idle") return;
    const timer = window.setTimeout(() => setState("idle"), 2500);
    return () => clearTimeout(timer);
  }, [state]);
  return <Button type="button" variant="ghost" icon={state === "copied" ? <Check size={14}/> : <Copy size={14}/>}
    onClick={async () => {
      try { await navigator.clipboard.writeText(body); setState("copied"); }
      catch { setState("failed"); }
    }}>
    <span aria-live="polite">{state === "copied" ? "已复制" : state === "failed" ? "请手动复制" : "复制正文"}</span>
  </Button>;
}

type Revision = Pick<Template, "body" | "version">;

function TemplateEditor({current, close, update}: {
  current: Template;
  close: () => void;
  update: (next: Template) => void;
}) {
  const id = useId();
  const path = "/api/episode-templates/" + current.id;
  const [history, setHistory] = useState<Revision[]>([]);
  const [target, setTarget] = useState("");
  const [draft, setDraft] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const globalRules = current.id === "01";
  const base = history.find(item => item.version === "1.0")?.body ?? "";
  const preview = history.find(item => item.version === target);
  const changed = globalRules ? [base, draft.trim()].filter(Boolean).join("\n\n") : draft.trim();
  const readOnly = ["15", "17"].includes(current.id);

  useEffect(() => {
    let active = true;
    httpClient.json<{versions: Revision[]}>(path, {method:"GET"}).then(({versions}) => {
      if (!active) return;
      const head = versions[0];
      if (!head) throw new Error();
      setHistory(versions);
      setDraft(globalRules ? head.body.slice(versions[versions.length-1].body.length).trim() : head.body);
    }).catch(() => { if (active) setError("暂时无法读取历史版本，请退出管理后重试。"); });
    return () => { active = false; };
  }, [path, globalRules]);

  async function publish() {
    if (!history.length || pending) return;
    setError("");
    setMessage("");
    if (!preview && !draft.trim()) {
      setError("请填写创作指导或选择要回退的版本。");
      return;
    }
    setPending(true);
    try {
      const result = await httpClient.json<Template>(path, {method:"POST", body:{
        expected_version:current.version,
        ...(preview ? {restore_version:preview.version} : {body:changed}),
      }});
      update(result);
      setHistory(items => [result,...items]);
      setTarget("");
      setDraft(globalRules ? result.body.slice(base.length).trim() : result.body);
      setMessage("已发布 v" + result.version + "，已提交的任务继续沿用原版本。");
    } catch (err) {
      setError(err instanceof Error ? err.message : "发布失败，请核对版本后重试。");
    } finally {
      setPending(false);
    }
  }

  return <form action={path} method="post" className={ui.editor}
    aria-label="管理提示词版本" onSubmit={event => {event.preventDefault(); void publish();}}>
    <small className={styles.helpText} id={id+"-scope"}>
      发布会更新所有用户的新任务。回退将重新发布选中的旧正文，历史记录保留。
      {globalRules && "全局保护规则固定，只可追加创作指导。"}
      {["13", "14", "16"].includes(current.id) && "用于长镜头适配，不能修改程序中的时长和接力限制。"}
      {readOnly && "此阶段使用程序执行。文字仅供人工查阅，不能修改时长、接力或质检算法。"}
    </small>
    {history.length > 0 && <>
      <SelectMenu label="历史版本" disabled={pending} value={target}
        options={[
          {value:"", label:"编辑当前版本 v" + current.version},
          ...history.slice(1).map(v => ({value:v.version, label:"查看 v" + v.version})),
        ]}
        onValueChange={value => { setTarget(value); setMessage(""); setError(""); }} />
      {preview ? <div className={ui.preview}>
        <b>回退预览 · v{preview.version}</b>
        <p className={ui.body}>{preview.body}</p>
      </div> : <>
        <label htmlFor={id}>{globalRules ? "补充创作指导" : "编辑正文"}</label>
        <textarea id={id} name="body" className={ui.body} rows={globalRules ? 4 : 10}
          aria-describedby={id+"-scope"} disabled={pending} required
          maxLength={globalRules ? 9998 - base.length : 10000} value={draft}
          onChange={event => {setDraft(event.target.value); setMessage(""); setError("");}}/>
      </>}
    </>}
    <div className={ui.actions}>
      {!!history.length && <Button type="submit" disabled={pending || (preview?.body ?? changed) === current.body}>
        {pending ? "正在发布…" : preview ? "回退到 v" + preview.version : "发布为新版本"}
      </Button>}
      <Button type="button" variant="ghost" disabled={pending} onClick={close}>退出管理</Button>
    </div>
    <small role="status">{message}</small>
    {error && <small role="alert">{error}</small>}
  </form>;
}
