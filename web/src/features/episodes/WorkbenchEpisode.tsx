import { useEffect, useRef, useState } from "react";
import { Button, Dialog } from "../../shared/ui";
import { batches, errorText, labels, type EpisodeState } from "./episodeBatch";
import { currentAction, followUp, performCurrent } from "./currentAction";
import { EpisodeRow } from "./EpisodeRow";
import { ProviderWaitNotice } from "./ProviderWaitNotice";
import styles from "./WorkbenchEpisode.module.css";
import runStyles from "./EpisodeRun.module.css";

function nextAction(state: EpisodeState) {
  const { id, episode, position, status } = state;
  const pid = episode.project_id;
  if (!pid || ["draft", "complete", "cancelled"].includes(status)) return;
  if (!episode.provider_wait && status === "paused") return {
    label: "继续已选集制作", note: "恢复项目中已选的分集，不会添加待制作的分集。",
    execute: () => batches.control(id, "resume"),
  };
  if (!episode.provider_wait && episode.stage === "requests" && episode.plan_id && !episode.error && !episode.task_id) {
    const plan = episode.plan_id;
    return {
      label: "确认并生成本集成片",
      note: `${state.video_model} · ${episode.units?.length ?? "—"} 个视频单元，确认后将提交本集视频并合成。`,
      execute: () => batches.confirmEpisode(id, pid, plan),
    };
  }
  const action = currentAction(state, episode, position);
  if (action) return {
    label: action.label,
    note: action.note + followUp(state, action.kind),
    execute: () => performCurrent(id, action),
  };
}

export function WorkbenchEpisode({ projectId, disabled }: { projectId: string; disabled: boolean }) {
  const [state, setState] = useState<EpisodeState | null>(null);
  const [confirmation, setConfirmation] = useState<EpisodeState | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const [readFailed, setReadFailed] = useState(false);
  const sending = useRef(false);
  useEffect(() => {
    if (confirmation || busy) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function read() {
      if (controller.signal.aborted) return;
      if (document.visibilityState === "hidden") return;
      try {
        const data = await batches.progress(projectId, controller.signal);
        if (controller.signal.aborted) return;
        setReadFailed(false);
        if (data?.episode?.project_id !== projectId) {
          setState(null);
          return;
        }
        setState(data);
        if (data.episode.provider_wait) {
          // Read the existing episode only. The server owns the provider check schedule.
          timer = setTimeout(read, data.episode.provider_wait === "checking" ? 6000 : 15000);
        } else if (data.status === "running" && !data.episode.error && !nextAction(data)) {
          timer = setTimeout(read, 6000);
        }
      } catch {
        if (!controller.signal.aborted) setReadFailed(true);
      }
    }
    function onVisible() {
      if (!document.hidden) {
        clearTimeout(timer);
        void read();
      }
    }
    void read();
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      controller.abort();
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [projectId, confirmation, busy, revision]);

  if (readFailed && !confirmation) {
    return <div className={styles.bar}>
      <span>暂时无法读取制作进度。</span>
      <Button onClick={() => setRevision(n => n + 1)}>刷新进度</Button>
    </div>;
  }
  if (!state) return null;
  const { episode, position, status } = state;
  if (["cancelled", "complete", "draft"].includes(status) || episode.stage === "complete") return null;
  const action = nextAction(confirmation ?? state);
  const summary = status === "paused" ? "已暂停"
    : episode.provider_wait_reason ? "上游订单待核对"
    : episode.error ? episode.error
    : episode.stage === "review" && episode.review_approved ? "方案已通过，等待继续制作"
    : labels[episode.stage] ?? episode.stage;
  const scope = status === "paused" ? "恢复已选集" : `第 ${position + 1} 集`;
  const checking = Boolean(episode.provider_wait);

  async function submit() {
    if (!action || disabled || sending.current) return;
    sending.current = true;
    setBusy(true);
    setError("");
    try {
      const updated = await action.execute();
      const current = updated.episodes[position];
      if (current?.project_id === projectId) setState({ ...updated, position, episode: current });
      setConfirmation(null);
    } catch (reason) {
      setError(errorText(reason));
      setConfirmation(null);
    } finally {
      sending.current = false;
      setBusy(false);
    }
  }

  return <section className={styles.bar} aria-label="本集制作进度">
    <div className={styles.summary}>
      <strong>第 {position + 1} 集</strong>
      <span>{summary}</span>
      {episode.provider_wait && <ProviderWaitNotice episode={episode} />}
      {error && <span role="alert">{error}</span>}
    </div>
    {action && <Button variant="primary" disabled={busy || disabled}
      title={disabled ? "请先保存当前修改" : undefined}
      onClick={() => checking ? void submit() : setConfirmation(state)}>
      {action.label}
    </Button>}
    {!action && episode.error && <Button disabled={busy} onClick={() => {
      setError("");
      setRevision(n => n + 1);
    }}>刷新进度</Button>}
    <Dialog open={Boolean(confirmation && action)} title={scope + " · 确认制作"}
      onClose={() => setConfirmation(null)} closeDisabled={busy}>
      {confirmation && action && <div className={runStyles.dialogStack}>
        <p>{action.note}</p>
        {status !== "paused" && <p className={runStyles.dialogNote}>仅处理第 {position + 1} 集，不会启动其他分集。</p>}
        {episode.stage === "requests" && status !== "paused" &&
          <EpisodeRow episode={episode} editable={false} busy={busy} />}
        <p className={runStyles.dialogNote}>按实际用量计费。</p>
        <div className={runStyles.dialogFooter}>
          <Button disabled={busy} onClick={() => setConfirmation(null)}>返回</Button>
          <Button variant="primary" disabled={disabled || busy} loading={busy} onClick={() => void submit()}>
            {action.label}
          </Button>
        </div>
      </div>}
    </Dialog>
  </section>;
}
