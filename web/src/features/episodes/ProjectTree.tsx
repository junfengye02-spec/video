import {
  AlertCircle,
  ChevronRight,
  Clapperboard,
  Clock,
  Film,
  Layers3,
} from "lucide-react";
import { useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { labels, type EpisodeProgress } from "./episodeBatch";
import styles from "./ProjectTree.module.css";

function getStatusLabel(status: string): string {
  return labels[status] ?? status;
}

function getStatusTone(status: string): "done" | "active" | "warn" | "error" | "idle" {
  switch (status) {
    case "complete":
      return "done";
    case "running":
    case "planning":
    case "images":
    case "preview":
    case "videos":
    case "compose":
    case "rendering":
      return "active";
    case "partial":
    case "review":
    case "requests":
    case "attention":
    case "paused":
      return "warn";
    case "cancelled":
      return "error";
    default:
      return "idle";
  }
}

function clampPercent(completed: number, total: number): number {
  if (total <= 0) return 0;
  return Math.max(0, Math.min(100, Math.round((completed / total) * 100)));
}

function formatDuration(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return "0s";
  const rounded = Math.round(seconds);
  if (rounded < 60) return `${rounded}s`;
  const mins = Math.floor(rounded / 60);
  const secs = rounded % 60;
  return secs > 0 ? `${mins}m${secs}s` : `${mins}m`;
}

// Keep a closing panel visible only for its exit transition. Collapsed projects
// have no live polls, media elements or focusable descendants.
function TreePanel({open, id, className, children}: {
  open: boolean; id: string; className: string; children: ReactNode;
}) {
  const [keep, setKeep] = useState(false);
  const panel = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    if (open) {
      setKeep(true);
      if (panel.current) panel.current.inert = false;
      return;
    }
    if (!panel.current || !window.matchMedia?.("(prefers-reduced-motion: no-preference)").matches) {
      setKeep(false);
      return;
    }
    panel.current.inert = true;
    const fallback = window.setTimeout(() => setKeep(false), 220);
    return () => window.clearTimeout(fallback);
  }, [open]);
  if (!open && !keep) return null;
  return <div className={styles.panel} ref={panel} id={id} data-open={open} aria-hidden={!open}
    onTransitionEnd={event => {
      if (!open && event.target === event.currentTarget && event.propertyName === "grid-template-rows") setKeep(false);
    }}>
    <div className={styles.clip}><div className={className}>{children}</div></div>
  </div>;
}

const primary: Record<string,string> = {
  requests:"核对视频", review:"审核并继续", paused:"继续制作", running:"查看进度",
  draft:"展开项目", attention:"处理异常", partial:"继续制作", complete:"查看成片",
};
export function ScriptProjectRow(props: {
  actions?: boolean;
  reviewApproved?: boolean;
  title: string;
  episodeCount: number;
  selectedCount?: number;
  completedCount: number;
  status: string;
  updatedAt: string;
  children: ReactNode | ((quick:boolean)=>ReactNode);
}) {
  const { title, episodeCount, completedCount, status, updatedAt, children } = props;
  const [expanded, setExpanded] = useState(false);
  const panelId = useId();
  const approved = status === "review" && props.reviewApproved;
  const statusLabel = approved ? "待继续" : getStatusLabel(status);
  const tone = getStatusTone(status);
  const selectedCount = props.selectedCount || episodeCount;
  const percent = clampPercent(completedCount, selectedCount);
  const [quick, setQuick] = useState(false);
  const action = approved ? "继续制作" : status === "partial" ? "选择待制作集" : primary[status];

  return (
    <section
      className={styles.projectRow}
      data-expanded={expanded ? "true" : "false"}
      data-tone={tone}
      data-actions={!!props.actions}
    >
      <button
        type="button"
        className={styles.projectTrigger}
        aria-expanded={expanded}
        aria-controls={panelId}
        onClick={() => { setQuick(false); setExpanded(current => !current); }}
      >
        <span className={styles.chevron} aria-hidden="true">
          <ChevronRight size={15} strokeWidth={2} />
        </span>

        <span className={styles.projectIcon} aria-hidden="true">
          <Clapperboard size={16} strokeWidth={1.75} />
        </span>

        <span className={styles.projectMain}>
          <span className={styles.projectTitle} title={title}>
            {title}
          </span>
          <span className={styles.projectMeta}>
            <span className={styles.metaItem}>
              <Layers3 size={12} strokeWidth={1.8} aria-hidden="true" />
              {episodeCount} 集
            </span>
          </span>
        </span>

        <span className={styles.projectProgress} aria-label={`已完成 ${completedCount} / ${selectedCount} 集`}>
          <span className={styles.progressTrack} aria-hidden="true">
            <span className={styles.progressFill} style={{ width: `${percent}%` }} />
          </span>
          <span className={styles.progressText}>
            {completedCount}/{selectedCount}
          </span>
        </span>

        <span className={styles.statusBadge} data-tone={tone}>
          <span className={styles.statusDot} aria-hidden="true" />
          {statusLabel}
        </span>

        <span className={styles.projectUpdated} title={updatedAt}>
          <Clock className={styles.updatedIcon} size={12} strokeWidth={1.8} aria-hidden="true" />
          {updatedAt}
        </span>
      </button>

      {props.actions && <div className={styles.quickCell}>
        {action && !expanded && <button type="button" className={styles.quick} aria-controls={panelId}
          onClick={() => { setQuick(true); setExpanded(true); }}>{action}</button>}
        {expanded && <button className={styles.quick} type="button" onClick={() => setExpanded(false)}>收起</button>}
      </div>}
      <TreePanel open={expanded} id={panelId} className={styles.projectChildren}>
        {typeof children === "function" ? children(quick) : children}
      </TreePanel>
    </section>
  );
}

export function ScriptEpisodeRow(props: {
  providerWait?: EpisodeProgress["provider_wait"];
  providerProgress?: EpisodeProgress["provider_progress"];
  taskStatus?: EpisodeProgress["task_status"];
  title: string;
  number: number;
  status: string;
  completed: number;
  total: number;
  shots?: number;
  seconds?: number;
  error?: string | null;
  children: ReactNode;
}) {
  const { title, number, status, completed, total, shots, seconds, error, children } = props;
  const [expanded, setExpanded] = useState(false);
  const panelId = useId();
  const videos = (status === "videos" || !!props.providerWait) && completed < total;
  const readings = videos ? props.providerProgress ?? [] : [];
  const partial = readings.reduce((sum, unit) => sum + unit.progress / 100, 0);
  const statusLabel = props.providerWait === "unconfirmed" ? "未确认生成结果"
    : props.providerWait === "checking" ? "生成结果核对中"
    : readings.length === 1
    ? `供应商 ${readings[0].progress}%`
    : readings.length > 1 ? `${readings.length} 个单元生成中`
    : videos && props.taskStatus === "waiting_provider" ? "等待供应商"
    : videos && props.taskStatus === "waiting_dependency" ? "等待前序单元"
    : videos && props.taskStatus === "queued" ? "视频排队中"
    : getStatusLabel(status);
  const tone = props.providerWait === "unconfirmed" ? "warn" : error ? "error" : getStatusTone(status);
  const percent = clampPercent(completed + partial, total);
  const displayNumber = String(number).padStart(2, "0");

  return (
    <div
      className={styles.episodeRow}
      data-expanded={expanded ? "true" : "false"}
      data-tone={tone}
    >
      <button
        type="button"
        className={styles.episodeTrigger}
        aria-expanded={expanded}
        aria-controls={panelId}
        onClick={() => setExpanded((current) => !current)}
      >
        <span className={styles.chevron} aria-hidden="true">
          <ChevronRight size={14} strokeWidth={2} />
        </span>

        <span className={styles.episodeNumber} aria-hidden={title.includes("第 " + number + " 集") || undefined} aria-label={`第 ${number} 集`}>
          {displayNumber}
        </span>

        <span className={styles.episodeMain}>
          <span className={styles.episodeTitle} title={title}>
            {title}
          </span>
          <span className={styles.episodeMeta}>
            {shots !== undefined ? (
              <span className={styles.metaItem}>
                <Film size={12} strokeWidth={1.8} aria-hidden="true" />
                {shots} 镜
              </span>
            ) : null}
            {seconds !== undefined ? (
              <span className={styles.metaItem}>
                <Clock size={12} strokeWidth={1.8} aria-hidden="true" />
                {formatDuration(seconds)}
              </span>
            ) : null}
            {error ? (
              <span className={styles.episodeError} title={error}>
                <AlertCircle size={12} strokeWidth={2} aria-hidden="true" />
                {error}
              </span>
            ) : null}
          </span>
        </span>

        <span className={styles.episodeProgress} aria-label={total > 0 ? `${videos ? "已完成视频单元" : "进度"} ${completed ?? 0} / ${total}` : undefined}>
          {total > 0 ? (
            <>
              <span className={styles.progressTrack} aria-hidden="true">
                <span className={styles.progressFill} style={{ width: `${percent}%` }} />
              </span>
              <span className={styles.progressText}>
                {completed}/{total}
              </span>
            </>
          ) : (
            <span className={styles.progressEmpty}>—</span>
          )}
        </span>

        <span className={styles.statusBadge} data-tone={tone}>
          <span className={styles.statusDot} aria-hidden="true" />
          {statusLabel}
        </span>
      </button>

      <TreePanel open={expanded} id={panelId} className={styles.episodeChildren}>
        {readings.length > 0 && <div className={styles.providerReadings}>
          <span>视频单元已完成 {completed}/{total}</span>
          {readings.map(unit => <span key={unit.position}>单元 {unit.position + 1} · 供应商 {unit.progress}%</span>)}
        </div>}
        {children}
      </TreePanel>
    </div>
  );
}
