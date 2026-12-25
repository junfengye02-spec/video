import { useEffect, useId, useRef, useState } from "react";
import { Download, Minus, Plus } from "lucide-react";
import { mediaUrl } from "../../api/client";
import { projectRoutes } from "../../app/routes";
import type { ShortDramaProjectResponse } from "../../domain/types";
import { downloadBlob } from "../../utils/downloadBlob";
import { generationService } from "../generation/GenerationService";
import { projectRepository } from "../projects/ProjectRepository";
import { canvasArchive } from "./canvasArchive";
import type { Unit } from "./episodeBatch";
import styles from "./EpisodeCanvas.module.css";

interface Props { projectId: string; units: Unit[]; editable: boolean }
interface Node {
  key: string;
  title: string;
  text: string;
  summary: string;
  x: number;
  y: number;
  parents: string[];
  image?: string | null;
}
const width = 176, height = 86, gap = 42;
const rowY = (row: number) => 19 + row * (height + 22);

function diagram(project: ShortDramaProjectResponse, units: Unit[]): Node[] {
  const assets = project.series_bible.assets ?? [];
  const shots = project.storyboard.shots;
  const nodes: Node[] = assets.map((asset, i) => ({
    key: "a:" + asset.id, title: asset.label, text: asset.prompt ?? "",
    summary: { character:"角色", scene:"场景", prop:"道具" }[asset.kind] + " · v" + (asset.version ?? 1),
    x: 16, y: rowY(i), parents: [],
    image: mediaUrl(asset.media_url ?? asset.reference_images?.[0], project.project.id),
  }));
  shots.forEach((shot, i) => nodes.push({
    key: "s:" + shot.id, title: "镜头 " + (i + 1), text: shot.prompt,
    summary: [shot.recommended_duration_seconds && shot.recommended_duration_seconds + " 秒", shot.beat].filter(Boolean).join(" · "),
    x: 16 + width + gap, y: rowY(i),
    parents: assets.filter(a => shot.asset_ids?.includes(a.id) || a.shot_ids?.includes(shot.id)).map(a => "a:" + a.id),
  }));
  units.forEach((unit, i) => {
    const prior = units.findIndex(u => u.id === unit.predecessor);
    const dependency = unit.predecessor
      ? prior >= 0 ? "承接单元 " + (prior + 1) + " 的尾帧" : "前序未载入"
      : "独立开场";
    nodes.push({
      key: "u:" + unit.id, title: "单元 " + (i + 1),
      summary: [unit.scene, unit.timeline + " 秒"].filter(Boolean).join(" · "),
      text: dependency + "\n请求 " + unit.requested + " 秒 · 采用 " + unit.timeline + " 秒",
      x: 16 + 2 * (width + gap), y: rowY(i),
      parents: [...unit.shots.map(id => "s:" + id), ...(unit.predecessor ? ["u:" + unit.predecessor] : [])],
    });
  });
  return nodes;
}

export function EpisodeCanvas(props: Props) {
  return <CanvasView key={props.projectId} {...props} />;
}

function CanvasView({projectId, units, editable}: Props) {
  const [project, setProject] = useState<ShortDramaProjectResponse>();
  const [selected, select] = useState("");
  const [zoom, setZoom] = useState(90);
  const [drafts, setDrafts] = useState<Record<string,string>>({});
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const viewport = useRef<HTMLDivElement>(null);
  const drag = useRef<{x:number;y:number}>();
  const field = useId();
  useEffect(() => {
    let active = true;
    projectRepository.refresh(projectId).then(
      data => { if (active) setProject(data); },
      () => { if (active) setError("画布加载失败，请重新打开。"); },
    );
    return () => { active = false; };
  }, [projectId]);
  if (!project) return error ? <p role="alert">{error}</p> : <progress aria-label="加载画布" />;

  const nodes = diagram(project, units);
  const byKey = new Map(nodes.map(n => [n.key, n]));
  const node = byKey.get(selected) ?? nodes.find(n => n.key.startsWith("s:")) ?? nodes[0];
  if (!node) return <p>本集尚未生成分镜。</p>;
  const id = node.key.slice(2);
  const shot = node.key.startsWith("s:") ? project.storyboard.shots.find(s => s.id === id) : undefined;
  const unit = node.key.startsWith("u:");
  const related = nodes.filter(n => n.parents.includes(node.key) || node.parents.includes(n.key));
  const workflow = project.creative_workflow;
  const asset = !unit && !shot ? project.series_bible.assets?.find(a => a.id === id) : undefined;
  const subject = shot ?? asset;
  const locked = !!subject && "locked" in subject && subject.locked === true;
  const scope = shot ? [shot.id] : unit ? units.find(u => u.id === id)?.shots ?? []
    : related.filter(n => n.key.startsWith("s:")).map(n => n.key.slice(2));
  const affected = units.filter(u => unit ? u.id === id : u.shots.some(s => scope.includes(s)));
  const successors = units.filter(u => affected.some(v => v.id === u.predecessor));
  const issues = (project.consistency_report?.issues ?? []).filter(i =>
    i.code !== "media_not_verified" && (!i.shot_id || scope.includes(i.shot_id))
  );
  const paragraphs = project.series_bible.project_brief?.split(/\r?\n/).filter(s => s.trim());
  const canEdit = editable && !locked && workflow?.phase === "approved" && (
    shot ? shot.status !== "generating" : !unit && workflow.planned_asset_ids.includes(id)
  );
  const draft = drafts[node.key] ?? node.text;
  const scale = zoom / 100;
  const w = Math.max(...nodes.map(n => n.x)) + width + gap;
  const h = Math.max(...nodes.map(n => n.y)) + height + 20;

  async function save() {
    if (!canEdit || busy || !draft.trim() || draft === node.text) return;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      if (shot) await generationService.saveShot(projectId, id, {prompt:draft});
      else await generationService.updatePlannedAssetPrompt(projectId, id, {prompt:draft});
      setMessage("提示词已保存，未提交生成。");
      const fresh = await projectRepository.refresh(projectId);
      setProject(fresh);
      setDrafts(prev => {
        const next = {...prev};
        delete next[node.key];
        return next;
      });
    } catch {
      setError("无法确认最新内容，请重新打开画布核对。");
    } finally {
      setBusy(false);
    }
  }

  function choose(key: string) {
    select(key);
    setMessage("");
    setError("");
  }

  return <section className={styles.canvas} aria-label="本集制作画布">
    <div className={styles.tools}>
      <button type="button" aria-label="缩小画布" disabled={zoom <= 50} onClick={() => setZoom(zoom - 10)}><Minus size={16}/></button>
      <button type="button" aria-label="恢复原始比例" onClick={() => setZoom(100)}>{zoom}%</button>
      <button type="button" aria-label="放大画布" disabled={zoom >= 150} onClick={() => setZoom(zoom + 10)}><Plus size={16}/></button>
      <button type="button" className={styles.export} onClick={() => downloadBlob(
        new Blob([new Uint8Array(canvasArchive(project))], {type:"application/zip"}), project.project.title + ".zip"
      )}><Download size={15}/> 导出画布</button>
    </div>
    <div className={styles.layout}>
      <div ref={viewport} className={styles.viewport} onPointerDown={e => {
        if (e.pointerType !== "mouse" || e.button !== 0 || (e.target as Element).closest("button")) return;
        e.currentTarget.setPointerCapture(e.pointerId);
        drag.current = {x: e.clientX + e.currentTarget.scrollLeft, y: e.clientY + e.currentTarget.scrollTop};
      }} onPointerMove={e => {
        if (!drag.current) return;
        e.currentTarget.scrollLeft = drag.current.x - e.clientX;
        e.currentTarget.scrollTop = drag.current.y - e.clientY;
      }} onLostPointerCapture={() => {drag.current = undefined;}}>
        <div style={{ width:w * scale, height:h * scale, overflow:"hidden" }}>
          <div className={styles.graph} style={{ width:w, height:h, transform:"scale(" + scale + ")" }}>
            <svg width={w} height={h} aria-hidden="true" fill="none">
              {nodes.map(n => n.parents.map(key => {
                const prior = byKey.get(key);
                if (!prior) return null;
                const x = prior.x + width, y = prior.y + height / 2, end = n.y + height / 2;
                const tail = prior.x === n.x;
                const path = tail ? `M${x},${y} C${x+40},${y} ${x+40},${end} ${x},${end}`
                  : `M${x},${y} C${x+28},${y} ${n.x-28},${end} ${n.x},${end}`;
                const active = key === node.key || n.key === node.key;
                return <path key={key} d={path} stroke={active ? "var(--color-accent)" : "var(--color-line-strong)"}
                  strokeWidth={active ? 2 : 1.5} strokeDasharray={tail ? "5 3" : undefined}/>;
              }))}
            </svg>
            {nodes.map(n => <button key={n.key} type="button" aria-label={n.title}
              className={styles.node} aria-pressed={node.key === n.key}
              style={{left:n.x, top:n.y, width, height}} onClick={() => choose(n.key)}>
              {n.image && <img src={n.image} alt="" loading="lazy" draggable={false}/>}
              <span><b>{n.title}</b><small>{n.summary}</small></span>
            </button>)}
          </div>
        </div>
      </div>
      <aside className={styles.detail}>
        <h4>{node.title}</h4>
        {node.image && <img src={node.image} alt={node.title + "主参考"}/>}
        {unit ? <p>{node.text}</p> : <>
          <label htmlFor={field}>提示词</label>
          <textarea id={field} rows={5} value={draft} readOnly={!canEdit || busy}
            onChange={e => {setDrafts({...drafts, [node.key]:e.target.value}); setMessage("");}}/>
          {canEdit && <>
            {shot?.history?.length && shot.history.length > 1 ? <details key={node.key}>
              <summary>载入历史提示词</summary>
              <div className={styles.links}>
                {shot.history.map(v => <button key={v.version} type="button" disabled={busy}
                  onClick={() => { setDrafts({...drafts, [node.key]:v.prompt}); setMessage(""); }}>
                  版本 {v.version}
                </button>)}
              </div>
            </details> : null}
            <button type="button" disabled={busy || !draft.trim() || draft === node.text}
              onClick={save}>保存提示词</button>
          </>}
          {!canEdit && <small>此节点当前只读</small>}
        </>}
        {!!shot?.source_paragraphs?.length && <details>
          <summary>原文第 {shot.source_paragraphs.join("、")} 段</summary>
          {shot.source_paragraphs.map(n => <p key={n}>{paragraphs?.[n - 1]}</p>)}
        </details>}
        {shot?.dialogue?.map((line, i) => <p key={i}>{line.speaker}「{line.text}」</p>)}
        <div className={styles.review}>
          <b>质检与修改范围</b>
          <small>画面、对白和交接状态未核验。请对照动作起止、口型和采用出点看片。</small>
          {issues.map((issue, i) => <small key={i}>{issue.message}</small>)}
          {!!affected.length && !unit && <small>修改涉及单元 {affected.map(u => units.indexOf(u) + 1).join("、")}，重做可能覆盖单元内其他镜头。</small>}
          {!!successors.length && <small>末态改变时，先复核单元 {successors.map(u => units.indexOf(u) + 1).join("、")} 的首帧。</small>}
        </div>
        {related.length > 0 && <div className={styles.links}>
          <small>关联节点</small>
          {related.map(n => <button type="button" key={n.key} aria-label={"定位" + n.title}
            onClick={() => {
              choose(n.key);
              const view = viewport.current;
              if (view) {
                view.scrollTop = (n.y + height / 2) * scale - view.clientHeight / 2;
                view.scrollLeft = (n.x + width / 2) * scale - view.clientWidth / 2;
              }
            }}>{n.title}</button>)}
        </div>}
        <a href={projectRoutes.storyboard(projectId)}>去分镜工作台检查或重做</a>
        <span role="status">{message}</span>
        {error && <span role="alert">{error}</span>}
      </aside>
    </div>
  </section>;
}
