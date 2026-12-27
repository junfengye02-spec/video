import { useEffect, useRef, useState } from "react";
import { AlertCircle, MoreHorizontal, Pause, Play, RefreshCw } from "lucide-react";
import { projectRoutes } from "../../app/routes";
import { Button, Dialog, Menu, MenuItem, Surface } from "../../shared/ui";
import { batches, labels, waitingToContinue, errorText, type EpisodeProgress, type Run } from "./episodeBatch";
import { currentAction, followUp, performCurrent, type CurrentAction } from "./currentAction";
import { ScriptEpisodeRow } from "./ProjectTree";
import { EpisodeAssets } from "./EpisodeAssets";
import { EpisodeRow } from "./EpisodeRow";
import { ProviderWaitNotice } from "./ProviderWaitNotice";
import styles from "./EpisodeStudio.module.css";
import runStyles from "./EpisodeRun.module.css";

const completionLabels: Record<NonNullable<EpisodeProgress["completion_status"]>, string> = {
  applied: "已采用自动补全的剧本",
  unchanged: "剧本检查完成，无需补全",
  skipped: "已跳过自动补全，保留原文",
};

const cleanupLabels: Record<NonNullable<EpisodeProgress["cleanup_status"]>, string> = {
  complete: "已采用 AI 清洗标注",
  fallback: "AI 清洗未成功，已按规则继续",
  pending: "规划时 AI 清洗待对账，已按规则继续",
  awaiting_payment: "AI 清洗未完成支付，已按规则继续",
};

function episodeError(episode: EpisodeProgress) {
  if (episode.plan_retry_key) return "规划失败，可重试";
  const failed = episode.asset_failures;
  if (failed?.length === 1) return `缺少参考图 · ${failed[0].label}`;
  return episode.error;
}

function episodeName(title: string) {
  return title.trim()
    .replace(/^第\s*[0-9一二三四五六七八九十百零〇两]+\s*集\s*[·：:—-]?\s*/, "")
    .replace(/\s*·\s*第\s*\d+\s*集$/, "");
}

type Confirmation =
  | {kind: "current"; target: CurrentAction}
  | {kind: "resume"; status: string}
  | {kind: "drafts"; positions: number[]; inherit?: boolean};

export function RunDashboard({ id, initial, onProgress, quick, assetsOnly = false }: {
  quick?: string;
  assetsOnly?: boolean;
  id: string; initial?: Run; onProgress?: (data: Run) => void;
}) {
  const [run, setRun] = useState<Run | undefined>(initial);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [relay, setRelay] = useState<Record<number, boolean>>({});
  const [confirmation, setConfirmation] = useState<Confirmation>();
  const [confirmCancel, setConfirmCancel] = useState(false);
  const [requestScope, setRequestScope] = useState<"all" | {index: number; pid: string; plan: string}>();
  const confirmRequests = !!requestScope;
  const singleRequest = requestScope === "all" ? undefined : requestScope;
  const [confirmAuto, setConfirmAuto] = useState(false);
  const [showContinue, setShowContinue] = useState(false);
  const [statusNotice, setStatusNotice] = useState("");
  const submitting = useRef(false);
  const episodeRefs = useRef<Record<number, HTMLDivElement | null>>({});

  useEffect(() => {
    if (initial) return;
    const controller = new AbortController();
    batches.get(id, controller.signal).then(data => {
      if (!controller.signal.aborted) setRun(data);
    }).catch(err => { if (!controller.signal.aborted) setError(errorText(err)); });
    return () => controller.abort();
  }, [id, initial]);

  useEffect(() => { if (run) onProgress?.(run); }, [run, onProgress]);

  useEffect(() => {
    if (!run || busy) return;
    const checking = run.episodes.some(e => e.provider_wait === "checking");
    const awaiting = run.episodes.some(e => e.provider_wait === "unconfirmed");
    if (run.status !== "running" && !checking && !awaiting) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function refresh(runId: string) {
      try {
        const latest = await batches.get(runId, controller.signal);
        if (!controller.signal.aborted) { setRun(latest); setError(""); }
      } catch (err) {
        if (!controller.signal.aborted) {
          setError(errorText(err));
          timer = setTimeout(() => void refresh(runId), 5000);
        }
      }
    }
    timer = setTimeout(() => void refresh(run.id), checking || run.status === "running" ? 2500 : 15000);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [run, busy]);

  async function perform(request: () => Promise<Run>, after?: () => void) {
    if (submitting.current) return;
    submitting.current = true;
    setBusy(true);
    setError("");
    setStatusNotice("");
    try {
      const updated = await request();
      setRun(updated);
      setConfirmation(undefined);
      setConfirmCancel(false);
      setRequestScope(undefined);
      setConfirmAuto(false);
      after?.();
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      setBusy(false);
      submitting.current = false;
    }
  }

  const handled = useRef(false);
  useEffect(() => {
    if (!quick || handled.current || !run || assetsOnly || busy) return;
    handled.current = true;
    if (quick === "requests" && run.status === "requests") setRequestScope("all");
    if (quick === "partial" && run.status === "complete") setShowContinue(true);
    if (quick === "paused" && run.status === "paused") setConfirmation({kind: "resume", status: run.status});
    const index = run.episodes.findIndex(e => quick === "attention" ? !!e.error || e.provider_wait === "unconfirmed" :
      quick === "review" ? e.stage === "review" : quick === "complete" && e.stage === "complete");
    if (index >= 0) {
      const target = currentAction(run, run.episodes[index], index);
      if (target && target.kind !== "recheck") setConfirmation({kind: "current", target});
      else focusEpisode(index, quick === "complete" ? "成片" : quick === "review" ? "审核方案" : "处理异常");
    }
  }, [quick, run, busy, assetsOnly]);

  if (!run) return error
    ? <div role="alert" className={styles.alert}>{error}<Button disabled={busy} onClick={() => void perform(() => batches.get(id))}>重试</Button></div>
    : <progress aria-label="读取项目分集" />;

  const running = run.status === "running";
  const cancelled = run.status === "cancelled";
  const totalCount = run.episodes.length;
  const doneCount = run.episodes.filter(e => e.stage === "complete").length;

  const drafts = run.episodes.flatMap((e, i) => e.stage === "draft" ? [i] : []);
  const activeCount = totalCount - drafts.length;
  const progressPercent = activeCount ? Math.round(doneCount / activeCount * 100) : 0;
  const canAdd = !cancelled && drafts.length > 0;
  const paused = run.status === "paused";
  const oneClick = run.auto && !run.review_requests && !paused;
  const isPartial = (run.status === "partial" || run.status === "complete") && drafts.length > 0;
  const draft = run.status === "draft";
  const singleDraft = draft && totalCount === 1 && oneClick;
  const closed = draft || cancelled || run.status === "complete";
  function addEpisodes(positions: number[], inherit?: boolean) {
    void perform(() => inherit !== undefined
      ? batches.startEpisode(id, positions[0], inherit, !isPartial)
      : isPartial ? batches.continueEpisodes(id, positions) : batches.continueEpisodes(id, positions, true), () => {
      setShowContinue(false);
      setStatusNotice(paused ? `已加入 ${positions.length} 集，恢复制作后启动。` : `已加入 ${positions.length} 集，按项目设置自动推进。`);
    });
  }
  const actions = run.episodes.map((episode, index) => currentAction(run, episode, index));
  const featured = actions.find(a => a && a.kind !== "review") ?? actions.find(Boolean);
  const highlightedWait = featured?.kind === "recheck" ? featured.index :
    !featured && !closed ? run.episodes.findIndex(e => e.provider_wait) : -1;
  const canResume = !featured && run.episodes.some(e => e.error && e.stage !== "review" &&
    !e.provider_wait && !e.retryable_video && !e.plan_retry_key && !e.asset_failures?.length);
  const target = confirmation?.kind === "current" ? confirmation.target : undefined;
  const active = target && actions[target.index];
  const stale = target
    ? !active || active.kind !== target.kind || active.pid !== target.pid || active.token !== target.token
    : confirmation?.kind === "resume" ? confirmation.status !== run.status || (!paused && !canResume)
    : confirmation?.kind === "drafts" && (!canAdd || confirmation.positions.some(i => !drafts.includes(i)));
  const scopeNote = drafts.length ? `不会启动其余 ${drafts.length} 集。` : "";

  function offer(choice: Confirmation) {
    setError("");
    setConfirmation(choice);
  }

  function actOnEpisode(item: CurrentAction) {
    if (item.kind === "recheck") {
      void perform(() => performCurrent(id, item), () => setStatusNotice(`已申请核对第 ${item.index + 1} 集的原任务。`));
    } else {
      offer({kind: "current", target: item});
    }
  }

  function confirmAction() {
    if (!confirmation || stale || busy) return;
    if (confirmation.kind === "drafts") return addEpisodes(confirmation.positions, confirmation.inherit);
    if (confirmation.kind === "resume") return action("resume");
    void perform(() => performCurrent(id, confirmation.target));
  }

  const waitingEntries = run.episodes
    .map((episode, index) => ({ episode, index }))
    .filter(({ episode }) => episode.stage === "requests");
  const pendingEntries = singleRequest ? waitingEntries.filter(entry => entry.index === singleRequest.index) : waitingEntries;
  const pendingEpisodes = pendingEntries.map(entry => entry.episode);
  const canConfirmRequests = waitingEntries.length > 0 && ["requests", "attention"].includes(run.status);
  const invalidRequest = !pendingEpisodes.length || pendingEpisodes.some(e => !e.plan_id || e.error || e.provider_wait || e.task_id)
    || (singleRequest ? !(running || canConfirmRequests) || pendingEpisodes[0]?.plan_id !== singleRequest.plan ||
        pendingEpisodes[0]?.project_id !== singleRequest.pid : !canConfirmRequests);
  const pendingUnitsKnown = pendingEpisodes.every(e => Array.isArray(e.units));
  const pendingUnits = pendingEpisodes.reduce((sum, e) => sum + (e.units?.length ?? 0), 0);
  const pendingRequestedKnown = pendingEpisodes.every(e => typeof e.requested_seconds === "number");
  const pendingRequestedSeconds = pendingEpisodes.reduce((sum, e) => sum + (e.requested_seconds ?? 0), 0);
  const pendingTimelineKnown = pendingEpisodes.every(e => typeof e.timeline_seconds === "number");
  const pendingTimelineSeconds = pendingEpisodes.reduce((sum, e) => sum + (e.timeline_seconds ?? 0), 0);

  const reviewEntry = run.episodes
    .map((episode, index) => ({ episode, index }))
    .find(({ episode }) => episode.stage === "review");
  const attentionEntry = run.episodes
    .map((episode, index) => ({ episode, index }))
    .find(({ episode }) => Boolean(episode.error) || episode.provider_wait === "unconfirmed" || episode.stage === "attention");

  const action = (name: Parameters<typeof batches.control>[1]) => {
    if (name === "confirm") {
      if (invalidRequest) {
        setError("部分分集缺少制作方案，请刷新后重试。");
        return;
      }
      if (singleRequest) {
        void perform(() => batches.confirmEpisode(id, singleRequest.pid, singleRequest.plan));
        return;
      }
      const plans = pendingEpisodes.map(e => e.plan_id!);
      void perform(() => batches.control(run.id, "confirm", plans));
      return;
    }
    void perform(() => batches.control(run.id, name));
  };

  function focusEpisode(index: number, label: string) {
    const node = episodeRefs.current[index];
    if (!node) return;
    node.scrollIntoView?.({ behavior: window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth", block: "center" });
    const trigger = node.querySelector<HTMLButtonElement>("button[aria-expanded]");
    if (trigger) {
      trigger.focus({ preventScroll: true });
      if (trigger.getAttribute("aria-expanded") === "false") {
        trigger.click();
      }
    }
    setStatusNotice(`已定位到第 ${index + 1} 集 · ${label}`);
  }

  return <div className={styles.studio}>
    {error && !confirmation && !confirmAuto && !confirmRequests && <div className={styles.alert} role="alert">
      <AlertCircle size={15} aria-hidden />
      <span>{error}</span>
    </div>}

    <Surface tone="raised" className={runStyles.runPanel}>
      {!assetsOnly && <div className={runStyles.runHead}>
        <div className={runStyles.runHeadTop}>
          <div className={runStyles.runSummary}>
            <strong className={runStyles.runHeadline}>
              {draft ? `待制作 · 共 ${totalCount} 集` : <>
                {isPartial ? "部分完成" : waitingToContinue(run) ? "待继续" : labels[run.status] ?? run.status} · 已完成 {doneCount} / {activeCount} 集{drafts.length > 0 && ` · 待制作 ${drafts.length} 集`}
              </>}
            </strong>
            <span className={runStyles.runMeta}>
              <span className={runStyles.metricMono}>{run.video_model}</span>
              <span aria-hidden>·</span>
              <span>{!run.auto ? "先审方案" : run.review_requests ? "生成视频前确认" : "自动制作"}</span>
              <span aria-hidden>·</span>
              <span>按实际用量计费</span>
            </span>
          </div>

          <div className={runStyles.headActions}>
            {running && <Button disabled={busy} icon={<Pause size={14} />} onClick={() => action("pause")}>
              暂停制作
            </Button>}

            {!running && !cancelled && run.status === "paused" && (
              <Button variant="primary" disabled={busy} icon={<Play size={14} />} onClick={() => offer({kind: "resume", status: run.status})}>
                继续已选集制作
              </Button>
            )}

            {canConfirmRequests && (
              <Button variant="primary" disabled={busy} onClick={() => setRequestScope("all")}>
                核对 {waitingEntries.length} 集视频
              </Button>
            )}

            {!featured && !canConfirmRequests && !running && run.status === "review" && reviewEntry && (
              reviewEntry.episode.project_id ? (
                <a className={runStyles.primaryLink} href={projectRoutes.planReview(reviewEntry.episode.project_id)}>
                  打开待审集
                </a>
              ) : (
                <Button variant="primary" onClick={() => focusEpisode(reviewEntry.index, "待审方案")}>
                  定位待审集
                </Button>
              )
            )}

            {!featured && !canConfirmRequests && !running && run.status === "attention" && attentionEntry && (
              attentionEntry.episode.stage === "review" && attentionEntry.episode.project_id ? (
                <a className={runStyles.primaryLink} href={projectRoutes.planReview(attentionEntry.episode.project_id)}>
                  去工作台核对方案
                </a>
              ) : (
                <Button variant={canResume ? "ghost" : "primary"} onClick={() => focusEpisode(attentionEntry.index, "待处理")}>
                  查看待处理集
                </Button>
              )
            )}

            {canAdd && singleDraft && (
              <Button variant="primary" icon={<Play size={14} />} disabled={busy}
                onClick={() => offer({kind:"drafts", positions: drafts})}>一键成片</Button>
            )}
            {canAdd && !singleDraft && (
              <Button variant={draft ? "primary" : "ghost"} disabled={busy} aria-expanded={showContinue}
                onClick={() => setShowContinue(current => !current)}>
                {showContinue ? "收起选集" : draft ? "选择集数" : `选择待制作集数 · ${drafts.length} 集`}
              </Button>
            )}

            {doneCount > 0 && (isPartial || (run.status === "complete" && drafts.length === 0)) && (
              <a className={run.status === "complete" && drafts.length === 0 ? runStyles.primaryLink : runStyles.workbenchLink}
                href={batches.exportUrl(run.id)} download>
                下载已完成
              </a>
            )}

            {run.status === "attention" && canResume &&
              <Button disabled={busy} onClick={() => offer({kind: "resume", status: run.status})}>修复后继续</Button>}
            <Menu label="更多项目操作" trigger={(props) => (
              <Button {...props} variant="ghost" icon={<MoreHorizontal size={15} />} aria-label="更多项目操作" disabled={busy}>
                更多
              </Button>
            )}>
              <MenuItem icon={<RefreshCw size={14} />} disabled={busy} onSelect={() => void perform(() => batches.get(run.id))}>
                刷新状态
              </MenuItem>
              {doneCount > 0 && !isPartial && !(run.status === "complete" && drafts.length === 0) && (
                <MenuItem onSelect={() => {
                  const link = document.createElement("a");
                  link.href = batches.exportUrl(run.id);
                  link.download = "";
                  link.click();
                }}>
                  下载已完成
                </MenuItem>
              )}
              {run.status === "review" && !run.auto && actions.filter(a => a?.kind === "review").length > 1 &&
                <MenuItem disabled={busy} onSelect={() => setConfirmAuto(true)}>批量通过并继续</MenuItem>}
              {!closed && !["requests", "review", "attention"].includes(run.status) && (
                <MenuItem disabled={busy} onSelect={() => {
                  if (run.auto) action("review");
                  else setConfirmAuto(true);
                }}>
                  {run.auto ? "后续方案先审核" : "切换为自动制作"}
                </MenuItem>
              )}
              {!closed && (
                <MenuItem danger disabled={busy} onSelect={() => setConfirmCancel(true)}>
                  取消后续步骤
                </MenuItem>
              )}
            </Menu>
          </div>
        </div>

        {featured && <div className={runStyles.currentAction}>
          <div>
            <strong>第 {featured.index + 1} 集 · {featured.kind === "review" ? (run.episodes[featured.index].review_approved ? "方案已通过" : "方案审核") :
              featured.kind === "recheck" ? "上游订单待核对" : "待处理"}</strong>
            {featured.kind === "recheck"
              ? <ProviderWaitNotice episode={run.episodes[featured.index]} projectHeld={run.held_units} />
              : <small>{featured.note}{followUp(run, featured.kind)}</small>}
          </div>
          <div className={runStyles.headActions}>
            {featured.kind === "review" &&
              <a className={runStyles.workbenchLink} href={projectRoutes.planReview(featured.pid)}>查看方案</a>}
            <Button disabled={busy} variant="primary" onClick={() => actOnEpisode(featured)}>{featured.label}</Button>
          </div>
        </div>}

        {!featured && highlightedWait >= 0 && <div className={runStyles.currentAction}>
          <div>
            <strong>第 {highlightedWait + 1} 集 · 上游订单核对中</strong>
            <ProviderWaitNotice episode={run.episodes[highlightedWait]} projectHeld={run.held_units} />
          </div>
        </div>}

        {running && (
          <div className={runStyles.runningStrip}>
            <div className={runStyles.progressTrack} role="progressbar"
              aria-label="项目制作进度" aria-valuemin={0} aria-valuemax={activeCount} aria-valuenow={doneCount}>
              <span className={runStyles.progressFill} style={{ width: `${progressPercent}%` }} />
            </div>
            <small className={runStyles.helperNote}>暂停只停止新派单，已提交请求仍会结算。</small>
          </div>
        )}

        {!running && run.status === "paused" && (
          <small className={runStyles.helperNote}>暂停仅停止新派单。点击「继续制作」恢复后续步骤，按实际用量计费。</small>
        )}

        {statusNotice && <small className={runStyles.helperNote} role="status">{statusNotice}</small>}
      </div>}

      {!assetsOnly && !closed && confirmCancel && (
        <div className={runStyles.cancelBox} role="alertdialog" aria-label="确认取消后续步骤">
          <span>已提交的请求仍会结算，取消后无法恢复此批次。</span>
          <div className={runStyles.cancelActions}>
            <Button disabled={busy} onClick={() => setConfirmCancel(false)}>返回</Button>
            <Button variant="danger" disabled={busy} onClick={() => action("cancel")}>确认取消</Button>
          </div>
        </div>
      )}

      {!assetsOnly && canAdd && showContinue && (
        <ContinueEpisodes key={drafts.join(",")} drafts={drafts} episodes={run.episodes} busy={busy}
          onClose={() => setShowContinue(false)}
          paused={paused} start={positions => offer({kind:"drafts", positions})} />
      )}

      <div className={runStyles.episodeList}>
        {run.episodes.map((episode, i) => (
          <div key={run.id + "-" + i} ref={el => { episodeRefs.current[i] = el; }} className={runStyles.episodeAnchor}>
            <ScriptEpisodeRow number={i + 1} title={episode.title}
              taskStatus={episode.task_status} providerProgress={episode.provider_progress} providerWait={episode.provider_wait}
              status={episode.error ? "attention" : episode.review_approved ? "待继续" : episode.priority ? "优先排队" : episode.stage} completed={episode.completed}
              total={episode.total} seconds={episode.timeline_seconds} shots={episode.shots} error={episodeError(episode)}>
              {!assetsOnly && (running || (canConfirmRequests && waitingEntries.length > 1)) &&
                episode.stage === "requests" && episode.project_id && episode.plan_id &&
                !episode.error && !episode.task_id && !episode.provider_wait && (
                <Button disabled={busy} onClick={() => {
                  setError("");
                  setRequestScope({ index: i, pid: episode.project_id!, plan: episode.plan_id! });
                }}>确认并生成本集成片</Button>
              )}
              {!assetsOnly && actions[i] && actions[i] !== featured && (
                <div className={runStyles.scopeBar}>
                  {actions[i]!.kind !== "recheck" && <small>{actions[i]!.note}{followUp(run, actions[i]!.kind)}</small>}
                  <Button disabled={busy} onClick={() => actOnEpisode(actions[i]!)}>{actions[i]!.label}</Button>
                </div>
              )}
              {!assetsOnly && <AssetRecovery episode={episode} />}
              {!assetsOnly && !closed && highlightedWait !== i && episode.provider_wait &&
                <ProviderWaitNotice episode={episode} projectHeld={run.held_units} />}
              {!assetsOnly && paused && !episode.provider_wait && episode.retryable_video &&
                <small className={runStyles.helperNote}>如需重试失败单元，请先恢复制作。</small>}
              {!assetsOnly && episode.completion_status && (
                <small className={runStyles.helperNote}>{completionLabels[episode.completion_status]}</small>
              )}
              {!assetsOnly && episode.cleanup_status && (
                <small className={runStyles.helperNote}>{cleanupLabels[episode.cleanup_status]}</small>
              )}
              {assetsOnly ? <EpisodeAssets key={episode.project_id} episode={episode} /> : episode.stage === "queued" && !episode.error ? (
                <div className={runStyles.scopeBar}>
                  <small>{closed ? "未开始制作" : "不打断在制集，空位释放时优先启动。"}</small>
                  {!closed && <Button disabled={busy || episode.priority}
                    onClick={() => void perform(() => batches.prioritize(run.id, i))}>
                    {episode.priority ? "已设为优先" : "优先制作本集"}
                  </Button>}
                </div>
              ) : episode.stage === "draft" ? (
                <div className={runStyles.scopeBar}>
                  {singleDraft ? <small>点击项目上方的「一键成片」，将自动规划分镜、准备资产并生成成片。</small> : canAdd ? <>
                    <small>沿用本项目的模型与审核方式，按实际用量计费。</small>
                    {i > 0 && run.episodes[i - 1].stage === "complete" && <label className={styles.checkRow}>
                      <input type="checkbox" checked={!!relay[i]} disabled={busy}
                        onChange={e => setRelay({ ...relay, [i]: e.target.checked })} />承接上集采用尾帧
                    </label>}
                    <Button disabled={busy} onClick={() => offer({kind: "drafts", positions: [i], inherit: !!relay[i]})}>
                      {paused ? "加入队列" : oneClick ? "一键成片" : "开始制作"} · 第 {i + 1} 集
                    </Button>
                  </> : <small>项目已取消</small>}
                </div>
              ) : <EpisodeRow key={episode.plan_id} episode={episode} editable={!running} busy={busy}
                regroup={episode.stage === "requests" && episode.plan_id && ["requests", "attention"].includes(run.status)
                  ? rules => void perform(() => batches.regroup(run.id, i, episode.plan_id!, rules))
                  : undefined} />}
            </ScriptEpisodeRow>
          </div>
        ))}
      </div>
    </Surface>

    <Dialog open={!!confirmation} closeDisabled={busy} onClose={() => setConfirmation(undefined)}
      title={target ? `第 ${target.index + 1} 集 · ${target.label}` :
        confirmation?.kind === "resume" ? "确认恢复制作" : paused ? "确认加入队列" : "确认开始制作"}>
      <div className={runStyles.dialogStack}>
        {error && <div role="alert" className={styles.alert}>{error}</div>}
        {stale && <div role="alert" className={styles.alert}>任务状态已变化，请返回后重新核对。</div>}
        {target && <>
          <p className={runStyles.dialogNote}>仅处理第 {target.index + 1} 集。{target.note}{followUp(run, target.kind)}{scopeNote}</p>
          {target.kind === "review" && <a className={runStyles.workbenchLink} href={projectRoutes.planReview(target.pid)}>查看方案</a>}
        </>}
        {confirmation?.kind === "resume" && <p className={runStyles.dialogNote}>
          恢复本项目中尚未完成的 {activeCount - doneCount} 集，沿用原审核设置，已提交的任务会先核对结果。{scopeNote}
        </p>}
        {confirmation?.kind === "drafts" && <p className={runStyles.dialogNote}>
          {paused ? "仅加入队列，恢复制作后启动" : "仅启动所选分集"}（第 {confirmation.positions.map(i => i + 1).join("、")} 集）。
          {confirmation.inherit && "承接上集尾帧。"}其他分集不受影响。{followUp(run, "plan")}
        </p>}
        <small className={runStyles.helperNote}>后续生成按实际用量计费。</small>
        <div className={runStyles.dialogFooter}>
          <Button disabled={busy} onClick={() => setConfirmation(undefined)}>返回</Button>
          <Button variant="primary" disabled={busy || !!stale} loading={busy} onClick={confirmAction}>
            {target ? target.kind === "review" ? "确认继续本集" : "确认重试本集"
              : confirmation?.kind === "resume" ? "确认恢复制作" : paused ? "确认加入队列" : "确认开始制作"}
          </Button>
        </div>
      </div>
    </Dialog>

    <Dialog
      open={confirmRequests}
      title={singleRequest ? `核对第 ${singleRequest.index + 1} 集视频` : `核对 ${pendingEntries.length} 集视频`}
      closeDisabled={busy}
      onClose={() => setRequestScope(undefined)}
    >
      <div className={runStyles.dialogStack}>
        {error && <div role="alert" className={styles.alert}>{error}</div>}
        <p className={runStyles.dialogNote}>
          {singleRequest ? `仅生成第 ${singleRequest.index + 1} 集视频并合成。` : "仅生成下列分集的视频并合成。"}
          按实际用量计费。{scopeNote}
        </p>

        <div className={runStyles.dialogTableWrap}>
          <table className={runStyles.dialogTable}>
            <thead>
              <tr>
                <th scope="col">分集</th>
                <th scope="col">单元</th>
                <th scope="col">请求</th>
                <th scope="col">成片</th>
              </tr>
            </thead>
            <tbody>
              {pendingEntries.map(({ episode, index }) => (
                <tr key={episode.plan_id ?? `pending-${index}`}>
                  <td>
                    <span className={runStyles.dialogEpTitle}>{[`第 ${index + 1} 集`, episodeName(episode.title)].filter(Boolean).join(" · ")}</span>
                  </td>
                  <td className={runStyles.tabular}>
                    {Array.isArray(episode.units) ? `${episode.units.length}` : "—"}
                  </td>
                  <td className={runStyles.tabular}>
                    {typeof episode.requested_seconds === "number" ? `${episode.requested_seconds}s` : "—"}
                  </td>
                  <td className={runStyles.tabular}>
                    {typeof episode.timeline_seconds === "number" ? `${episode.timeline_seconds}s` : "—"}
                  </td>
                </tr>
              ))}
            </tbody>
            <tfoot>
              <tr>
                <th scope="row">合计 {pendingEntries.length} 集</th>
                <td className={runStyles.tabular}>{pendingUnitsKnown ? `${pendingUnits}` : "—"}</td>
                <td className={runStyles.tabular}>{pendingRequestedKnown ? `${pendingRequestedSeconds}s` : "—"}</td>
                <td className={runStyles.tabular}>{pendingTimelineKnown ? `${pendingTimelineSeconds}s` : "—"}</td>
              </tr>
            </tfoot>
          </table>
        </div>

        {invalidRequest && (
          <div className={styles.alert} role="alert">
            <AlertCircle size={14} aria-hidden />
            <span>待确认方案缺失或已变化，请关闭后刷新状态再核对。</span>
          </div>
        )}

        <div className={runStyles.dialogFooter}>
          <Button disabled={busy} onClick={() => setRequestScope(undefined)}>返回</Button>
          <Button variant="primary" disabled={busy || invalidRequest} loading={busy} onClick={() => action("confirm")}>
            {singleRequest ? `确认生成第 ${singleRequest.index + 1} 集成片` : `确认并生成这 ${pendingEntries.length} 集视频`}
          </Button>
        </div>
      </div>
    </Dialog>

    <Dialog
      open={confirmAuto}
      title="确认自动制作"
      closeDisabled={busy}
      onClose={() => setConfirmAuto(false)}
    >
      <div className={runStyles.dialogStack}>
        {error && <div role="alert" className={styles.alert}>{error}</div>}
        <p className={runStyles.dialogNote}>
          切换后，所有待审及后续方案将自动通过，按实际用量计费。
          {run.review_requests ? "生成视频前仍需你确认。" : "随后自动生成视频并合成。"}
          {run.status === "paused" ? " 当前项目已暂停，确认后将立即恢复制作。" : " 若有待继续步骤，将自动推进并产生费用。"}
        </p>
        <div className={runStyles.dialogFooter}>
          <Button disabled={busy} onClick={() => setConfirmAuto(false)}>返回</Button>
          <Button variant="primary" disabled={busy} loading={busy} onClick={() => action("auto")}>
            {run.status === "paused" ? "确认并恢复自动制作" : "确认切换为自动制作"}
          </Button>
        </div>
      </div>
    </Dialog>
  </div>;
}

function ContinueEpisodes({ drafts, episodes, busy, paused, onClose, start }: {
  paused: boolean; drafts: number[]; episodes: EpisodeProgress[]; busy: boolean; onClose: () => void; start: (positions: number[]) => void;
}) {
  const [selected, setSelected] = useState<number[]>([]);
  const allSelected = selected.length === drafts.length;

  return <section className={runStyles.continuePanel} aria-label="选择剩余分集">
    <div className={runStyles.continueHead}>
      <strong>选择要生成的分集（已选 {selected.length} / {drafts.length}）</strong>
      <div className={runStyles.continueHeadActions}>
        <Button variant="ghost" disabled={busy} onClick={() => setSelected(allSelected ? [] : drafts)}>
          {allSelected ? "取消全选" : "全选"}
        </Button>
        <Button variant="ghost" disabled={busy} onClick={onClose}>收起</Button>
      </div>
    </div>
    <small className={runStyles.helperNote}>沿用当前模型与审核方式，按实际用量计费。未选分集保留为待制作；如需承接上集尾帧，请单独展开该集启动。</small>
    <div className={runStyles.continueGrid}>
      {drafts.map(i => (
        <label key={i} className={runStyles.continueItem}>
          <input type="checkbox" disabled={busy} checked={selected.includes(i)} onChange={e =>
            setSelected(e.target.checked ? [...selected, i].sort((a, b) => a - b) : selected.filter(n => n !== i))} />
          <span>第 {i + 1} 集</span>
          <span className={runStyles.continueTitle}>{episodeName(episodes[i]?.title ?? "")}</span>
        </label>
      ))}
    </div>
    <div className={runStyles.continueFoot}>
      <Button disabled={busy || !selected.length} variant="primary" loading={busy} onClick={() => start(selected)}>
        {paused ? "加入队列" : "开始生成这"} {selected.length} 集
      </Button>
    </div>
  </section>;
}


function AssetRecovery({ episode }: {episode: EpisodeProgress}) {
  const {asset_failures: failures, asset_retry_key: key} = episode;
  if (episode.stage !== "images") return null;
  if (!episode.error && ["failed", "partial_failure"].includes(episode.task_status ?? "")) {
    return <small role="status" className={runStyles.helperNote}>正在核对出图回执，已完成的参考图会保留。</small>;
  }
  if (!failures?.length) return null;
  const count = failures.filter(f => f.retryable).length;
  return <div className={runStyles.assetRecovery}>
    <div className={runStyles.assetDetails} role="alert">
      {failures.map((failure, index) => <div key={index}>
        <strong>{failure.label}</strong> · {failure.reason}
        {failure.retryable && "，本次未从钱包扣费"}
      </div>)}
      {key && <small className={runStyles.helperNote}>
        只补 {count} 张图，保留已完成的 {episode.completed} 张。
      </small>}
    </div>
  </div>;
}
