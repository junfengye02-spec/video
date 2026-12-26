import { lazy, Suspense, useState } from "react";
import { AlertCircle, ChevronDown, ExternalLink, Film, LayoutGrid, List } from "lucide-react";
import { mediaUrl } from "../../api/client";
import { projectRoutes } from "../../app/routes";
import { httpClient } from "../../platform/http/HttpClient";
import { Button } from "../../shared/ui";
import { projectRepository } from "../projects/ProjectRepository";
import { errorText, type EpisodeProgress, type Grouping } from "./episodeBatch";
import { EpisodeShots } from "./EpisodeShots";
import { EpisodeBoundaries } from "./EpisodeBoundaries";
import styles from "./EpisodeStudio.module.css";
import runStyles from "./EpisodeRun.module.css";

const EpisodeCanvas = lazy(() => import("./EpisodeCanvas").then(m => ({ default: m.EpisodeCanvas })));

const modeNames: Record<string, string> = {
  text_to_video: "文生视频", image_to_video: "图生视频",
  first_last_frame_to_video: "首尾帧生成", reference_to_video: "参考图生成",
  reference_image_to_video: "参考图生成",
};
const roleNames: Record<string, string> = {
  start_frame: "首帧", end_frame: "尾帧", character: "角色", scene: "场景", prop: "道具",
};

type Preview = {
  model?: string; size?: string;
  unit_id: string; prompt: string; seconds: string; operation: string; status: string; error?: string;
  images: { image_index: number; role: string; view?: "face" | "full_body"; asset_id?: string | null; media_url?: string; label?: string; sha256?: string }[];
};

export function EpisodeRow({ episode: e, editable, busy, regroup }: {
  episode: EpisodeProgress; editable: boolean; busy: boolean; regroup?: (rules: Grouping) => void;
}) {
  const [canvas, setCanvas] = useState(false);
  const [preview, setPreview] = useState<Preview[]>();
  const [inspecting, setInspecting] = useState(false);
  const [error, setError] = useState("");
  const [url, setUrl] = useState<string | null>(null);
  const pid = e.project_id;
  const units = e.units ?? [];
  const finished = e.stage === "complete" || e.stage === "rendering";
  function requestStatus(p: Preview) {
    if (finished) return "已生成";
    if (p.status === "blocked") return "受阻";
    const unit = units.find(u => u.id === p.unit_id);
    if (unit?.predecessor && unit.inherit_tail === false) return "同场串行 · 独立起幅";
    if (e.stage === "videos") return p.status === "ready" ? "独立生成" : "尾帧接力";
    return p.status === "ready" ? "可提交" : "等待接力";
  }

  async function inspect() {
    if (!pid || !e.plan_id) return;
    if (preview) { setPreview(undefined); return; }
    setInspecting(true);
    try {
      const route = "/api/projects/" + encodeURIComponent(pid) + "/generation-plan/" + encodeURIComponent(e.plan_id) + "/requests";
      const data = await httpClient.json<{ requests: Preview[] }>(route, { method: "GET" });
      setPreview(data.requests);
      setError("");
    } catch (err) { setError(errorText(err)); }
    finally { setInspecting(false); }
  }

  async function loadFilm() {
    if (!pid) return;
    try {
      const project = await projectRepository.refresh(pid);
      const link = mediaUrl(project.final_path, pid);
      if (!link) throw new Error("请在成片页面检查素材有效期");
      setUrl(link);
      setError("");
    } catch (err) { setError(errorText(err)); }
  }

  const unitSummary = [
    typeof e.shots === "number" ? `${e.shots} 镜` : "",
    `${units.length} 个单元`,
    typeof e.requested_seconds === "number" ? `请求 ${e.requested_seconds} 秒` : "",
    typeof e.timeline_seconds === "number" ? `采用 ${e.timeline_seconds} 秒` : "",
  ].filter(Boolean).join(" · ");

  return <section className={runStyles.row}>
    {e.error && !e.asset_failures?.length && <div className={styles.alert} role="alert">
      <AlertCircle size={14} aria-hidden />
      <span>{e.error}</span>
    </div>}

    {!!e.repair_attempts && <small className={runStyles.helperNote}>分镜自动校对 · {e.repair_attempts} 轮</small>}
    {!!e.review_issues?.length && <div className={runStyles.issuesList}>
      {e.review_issues.map((issue, i) => <small key={i}>{issue}</small>)}
    </div>}

    {e.stage === "planning" && !e.error && <small className={runStyles.helperNote}>
      正在自动规划分镜与资产，可离开页面，无需手动开始。
    </small>}
    {pid && (e.stage !== "planning" || (e.error && !e.plan_retry_key)) && <div className={runStyles.rowActions}>
      <a className={runStyles.workbenchLink} href={e.stage === "review" ? projectRoutes.planReview(pid) : e.stage === "complete" ? projectRoutes.production(pid) : projectRoutes.storyboard(pid)}>
        <ExternalLink size={13} aria-hidden />
        <span>{e.stage === "review" ? "打开方案审核" : e.stage === "complete" ? "进入成片页" : "进入工作台"}</span>
      </a>
      {e.stage === "complete" && <Button icon={<Film size={14} />} onClick={() => void loadFilm()}>播放成片</Button>}
      <div className={runStyles.secondaryActions}>
        <a className={runStyles.subtleLink} href={projectRoutes.resources(pid)}>本集资产</a>
        {!!e.shots && <Button variant="ghost" icon={canvas ? <List size={14} /> : <LayoutGrid size={14} />} aria-pressed={canvas} onClick={() => setCanvas(!canvas)}>
          {canvas ? "切回列表" : "查看画布"}
        </Button>}
        {e.plan_id && <Button variant="ghost" loading={inspecting} onClick={() => void inspect()}>
          {preview ? "收起请求与附件" : "查看请求与附件"}
        </Button>}
      </div>
    </div>}

    {error && <div className={styles.alert} role="alert">
      <AlertCircle size={14} aria-hidden />
      <span>{error}</span>
    </div>}

    {url && <a className={runStyles.workbenchLink} download={e.title + ".mp4"} href={url}>下载本集成片</a>}
    {url && <video className={runStyles.film} src={url} controls playsInline preload="metadata" aria-label={e.title} />}

    {!canvas && pid && !!e.shots && <EpisodeShots key={pid} projectId={pid} episode={e} />}
    {canvas && pid ? <Suspense fallback={<p className={styles.helpText}>加载画布…</p>}><EpisodeCanvas projectId={pid} units={units} editable={editable} /></Suspense> :
      !!units.length && <details className={runStyles.unitDetails}>
        <summary>
          <span>{unitSummary}</span>
          <ChevronDown size={14} aria-hidden />
        </summary>
        <div className={runStyles.unitList}>
          {units.map((u, i) => {
            const predecessor = units.findIndex(other => other.id === u.predecessor);
            return <div className={runStyles.unit} key={u.id}>
              <div className={runStyles.unitMain}>
                <strong>单元 {i + 1} · {u.shots.length} 镜</strong>
                <span className={styles.badge}>{u.predecessor ? u.inherit_tail === false ? "等待前序 · 独立起幅" : predecessor >= 0 ? "接单元 " + (predecessor + 1) + " 尾帧" : "等待指定前序" : "独立开场"}</span>
              </div>
              <small className={styles.helpText}>请求 {u.requested} 秒 · 采用 {u.timeline} 秒</small>
              {u.operation && <small className={styles.helpText}>{modeNames[u.operation] ?? u.operation}
                {!!u.reference_ids?.length && <> · 已绑定 {u.reference_ids.length} 项资产</>}
              </small>}
              {u.reason && <small className={runStyles.unitReason}>{u.reason}</small>}
            </div>;
          })}
        </div>
      </details>}

    {regroup && <EpisodeBoundaries episode={e} busy={busy} apply={regroup} />}
    {preview && <div className={runStyles.jobs}>
      <div className={runStyles.jobsHead}>
        <span className={styles.fieldLabelMuted}>生成请求与附件 · {preview.length}</span>
        <Button variant="ghost" onClick={() => setPreview(undefined)}>收起请求</Button>
      </div>
      {preview.map((p, i) => <details className={runStyles.jobCard} key={p.unit_id}>
        <summary>
          单元 {i + 1} · {p.seconds} 秒 · {modeNames[p.operation] ?? p.operation} · {requestStatus(p)}
        </summary>
        <div className={runStyles.jobBody}>
          {p.model && <small className={styles.helpText}>{[p.model, p.size].filter(Boolean).join(" · ")}</small>}
          {p.error && <div className={styles.alert} role="alert"><AlertCircle size={14} aria-hidden /><span>{p.error}</span></div>}
          {!!p.images?.length && <div className={runStyles.imageTags}>
            {p.images.map(image => {
              const role = roleNames[image.role] ?? image.role;
              const relay = finished || e.stage === "videos" ? "前序单元尾帧" : "等待前序尾帧";
              const name = image.label || image.asset_id || (image.role === "start_frame" ? relay : "待绑定");
              const src = mediaUrl(image.media_url, pid);
              return <span className={runStyles.imageTag} key={image.image_index}>
                {src && <a href={src} target="_blank" rel="noreferrer" data-view={image.view}>
                  <img loading="lazy" width={64} height={64} alt={role + " · " + name}
                    src={src + "?v=" + encodeURIComponent(image.sha256 ?? "")} />
                </a>}
                图 {image.image_index} · {role} · {name}
              </span>;
            })}
          </div>}
          <p className={runStyles.prompt}>{p.prompt}</p>
        </div>
      </details>)}
    </div>}

    {e.stage === "complete" && <small className={runStyles.completeNote}>成片已合成。角色、动作、口型和对白仍需看片确认。</small>}
  </section>;
}
