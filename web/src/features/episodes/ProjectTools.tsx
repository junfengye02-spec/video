import { lazy, Suspense, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { mediaUrl } from "../../api/client";
import { projectRoutes } from "../../app/routes";
import { getStrings } from "../../i18n";
import { Button } from "../../shared/ui";
import { GenerationModelPicker } from "../generation/GenerationModelPicker";
import { projectRepository } from "../projects/ProjectRepository";
import { batches, type Run } from "./episodeBatch";
import { defaultsKey, initialModels, readModels } from "./modelDefaults";
import { ScriptEpisodeRow } from "./ProjectTree";
import styles from "./ProjectTools.module.css";

const Canvas = lazy(() => import("./EpisodeCanvas").then(m => ({default:m.EpisodeCanvas})));

export function ModelDefaults() {
  const [models, setModels] = useState(readModels);
  const [message, setMessage] = useState("");
  const [available, setAvailable] = useState<boolean | null>(null);
  return <section className={styles.prefs}>
    <h1>默认模型</h1>
    <p>保存在此浏览器，仅对之后新建的项目生效。每部剧也可以单独调整。</p>
    {(["text", "image", "video"] as const).map((key, i) =>
      <GenerationModelPicker key={key} capability={key} strings={getStrings("zh").modelCatalog}
        label={["导演与分镜","资产参考图","分镜视频"][i]} required value={models[key]}
        onAvailabilityChange={key === "video" ? setAvailable : undefined}
        onChange={value => { setMessage(""); setModels({...models, [key]:value}); }} />)}
    <div className={styles.actions}>
      <Button variant="primary" disabled={!available} onClick={() => {
        try { localStorage.setItem(defaultsKey, JSON.stringify(models)); setMessage("已保存"); }
        catch { setMessage("浏览器未允许保存，请在新建项目时选择模型。"); }
      }}>保存为默认</Button>
      <Button variant="ghost" onClick={() => { setModels(initialModels); setMessage("已恢复初始选项，保存后生效。"); }}>恢复初始选项</Button>
      <span role="status">{message}</span>
    </div>
  </section>;
}

function Film({pid, title}: {pid:string; title:string}) {
  const [url, setUrl] = useState<string | null>();
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let active = true;
    projectRepository.refresh(pid).then(data => {
      if (active) setUrl(mediaUrl(data.final_path, pid));
    }).catch(() => { if (active) setUrl(null); });
    return () => {active = false;};
  }, [pid, attempt]);
  return <div className={styles.film}>
    {url ? <video controls preload="metadata" playsInline aria-label={title} src={url} onError={() => setUrl(null)}/> :
      url === null ? <div role="alert">暂时无法读取成片。<Button onClick={() => {setUrl(undefined); setAttempt(v=>v+1);}}>重新加载</Button></div>
      : <progress aria-label="加载成片"/>}
    <div className={styles.actions}>
      {url && <a href={url} download={title+".mp4"}>下载本集</a>}
      <Link to={projectRoutes.production(pid)}>查看制作记录</Link>
    </div>
  </div>;
}

export function ProjectCollection({id, films}: {id:string; films:boolean}) {
  const [run, setRun] = useState<Run>();
  const [retry, setRetry] = useState(0);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const ctrl = new AbortController();
    setFailed(false);
    batches.get(id, ctrl.signal).then(value => {
      if (!ctrl.signal.aborted) setRun(value);
    }).catch(() => { if (!ctrl.signal.aborted) setFailed(true); });
    return () => ctrl.abort();
  }, [id, retry]);
  if (failed) return <div role="alert">加载失败 <Button onClick={() => setRetry(v=>v+1)}>重试</Button></div>;
  if (!run) return <progress aria-label="读取分集"/>;
  const rows = run.episodes.flatMap((e, index) => {
    const pid = e.project_id;
    if (!pid || (films ? e.stage !== "complete" : !e.shots)) return [];
    return [<ScriptEpisodeRow key={pid} number={index+1} title={e.title} status={e.stage}
      total={e.total} completed={e.completed} shots={e.shots} seconds={e.timeline_seconds}>
      {films ? <Film pid={pid} title={e.title}/> : <Suspense fallback={<progress aria-label="加载画布"/>}>
        <Canvas projectId={pid} units={e.units ?? []} editable={run.status !== "running"} />
      </Suspense>}
    </ScriptEpisodeRow>];
  });
  return <div className={styles.collection}>
    {films && run.status === "complete" && rows.length > 0 && <a href={batches.exportUrl(id)} download>下载全部成片 · {rows.length} 集</a>}
    {rows.length ? rows : <p>{films ? "暂无已完成的成片。" : "分镜规划完成后可打开本集画布。"}</p>}
  </div>;
}
