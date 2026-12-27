import { parseScript } from "./scriptImport";
import type { DraftProjectRequest } from "../../domain/types";
import { httpClient } from "../../platform/http/HttpClient";

export type Ratio = NonNullable<DraftProjectRequest["script_aspect_ratio"]>;
export interface Episode { title: string; script: string; context?: string }
export interface Unit {
  id: string; shots: string[]; scene: string | null; predecessor: string | null; inherit_tail?: boolean;
  reference_ids?: string[]; operation?: string;
  requested: number; timeline: number; reason?: string;
}
export interface Grouping { force_cut_after: string[]; force_merge_after: string[] }
export interface EpisodeProgress {
  task_status?: string | null;
  provider_wait?: "checking" | "unconfirmed";
  provider_wait_seconds?: number;
  provider_wait_reason?: "unconfirmed" | "task_missing";
  provider_wait_positions?: number[];
  provider_next_check_at?: string;
  provider_manual_review?: boolean;
  retryable_video?: boolean;
  video_retry_key?: string;
  plan_retry_key?: string;
  review_approved?: boolean;
  review_token?: string;
  asset_retry_key?: string;
  asset_failures?: {label: string; reason: string; retryable: boolean}[];
  provider_progress?: { position: number; progress: number }[];
  completion_status?: "applied" | "unchanged" | "skipped";
  cleanup_status?: "complete" | "fallback" | "pending" | "awaiting_payment";
  reused_assets?: string[]; waiting_assets?: string[];
  repair_attempts?: number; priority?: boolean; manual_groups?: Grouping;
  title: string; project_id: string | null; task_id: string | null; stage: string;
  completed: number; total: number; error: string | null; plan_id?: string;
  shots?: number; requested_seconds?: number; timeline_seconds?: number; units?: Unit[];
  review_issues?: string[];
}
export interface RunSummary {
  id: string; title: string; status: string; created_at: string;
  review_approved?: boolean;
  updated_at?: string; episode_count?: number; selected_count?: number; completed_count?: number; project_ids?: string[];
}
export interface Run extends Omit<RunSummary, "title"> {
  episodes: EpisodeProgress[]; budget_units: number | null; spent_units: number;
  held_units: number; auto: boolean; review_requests?: boolean; video_model: string;
}
export type EpisodeState = Pick<Run, "id" | "status" | "auto" | "video_model" | "review_requests"> & {
  position: number; episode: EpisodeProgress;
};
export function waitingToContinue(run: Run) {
  const waiting = run.episodes.filter(e => e.stage === "review");
  return run.status === "review" && waiting.length > 0 && waiting.every(e => e.review_approved);
}

export const labels: Record<string, string> = {
  partial: "待续制", draft: "待制作", queued: "待启动", planning: "规划分镜与资产", review: "待审核", images: "准备参考图",
  preview: "组合镜头", requests: "待确认视频", videos: "生成视频", compose: "检查素材", rendering: "合成中",
  complete: "已完成", cancelled: "已取消后续步骤", running: "制作中", paused: "已暂停", attention: "待处理",
};

export function parseEpisodes(script: string, title: string): Episode[] {
  return parseScript(script, title).episodes;
}

const root = "/api/episode-runs";
export const batches = {
  exportUrl: (id: string) => root + "/" + encodeURIComponent(id) + "/export",
  list: () => httpClient.json<{ runs: RunSummary[] }>(root, { method: "GET" }),
  get: (id: string, signal?: AbortSignal) => httpClient.json<Run>(root + "/" + encodeURIComponent(id), { method: "GET", signal }),
  start: (body: unknown) => httpClient.json<Run>(root, { method: "POST", body }),
  regroup: (id: string, index: number, plan: string, rules: Grouping) =>
    httpClient.json<Run>(root + "/" + encodeURIComponent(id) + "/episodes/" + index + "/regroup",
      {method:"POST", body:{plan_id:plan, ...rules}}),
  recheck: (id: string, project: string) =>
    httpClient.json<Run>(root + "/" + encodeURIComponent(id) + "/episodes/" + encodeURIComponent(project) + "/recheck",
      { method: "POST" }),
  progress: (project: string, signal?: AbortSignal) =>
    httpClient.json<EpisodeState | null>("/api/projects/" + encodeURIComponent(project) + "/episode-progress",
      { method: "GET", signal }),
  continueReview: (id: string, project: string, token: string) =>
    httpClient.json<Run>(root + "/" + encodeURIComponent(id) + "/episodes/" + encodeURIComponent(project) + "/continue-review",
      { method: "POST", body: { review_token: token } }),
  confirmEpisode: (id: string, project: string, plan: string) =>
    httpClient.json<Run>(root + "/" + encodeURIComponent(id) + "/episodes/" + encodeURIComponent(project) + "/confirm-video",
      { method: "POST", body: { plan_id: plan } }),
  retryAssets: (id: string, project: string, key: string) =>
    httpClient.json<Run>(root + "/" + encodeURIComponent(id) + "/episodes/" + encodeURIComponent(project) + "/retry-assets",
      { method: "POST", body: { retry_key: key } }),
  retryPlan: (id: string, project: string, key: string) =>
    httpClient.json<Run>(root + "/" + encodeURIComponent(id) + "/episodes/" + encodeURIComponent(project) + "/retry-plan",
      { method: "POST", body: { retry_key: key } }),
  retryVideo: (id: string, project: string, key: string) =>
    httpClient.json<Run>(root + "/" + encodeURIComponent(id) + "/episodes/" + encodeURIComponent(project) + "/retry-video",
      { method: "POST", body: { retry_key: key } }),
  prioritize: (id: string, index: number) =>
    httpClient.json<Run>(root + "/" + encodeURIComponent(id) + "/episodes/" + index + "/prioritize", {method:"POST"}),
  continueEpisodes: (id: string, positions: number[], append = false) =>
    httpClient.json<Run>(root + "/" + encodeURIComponent(id) + "/episodes/start" + (append ? "?append=true" : ""), {method:"POST", body:{positions}}),
  startEpisode: (id: string, index: number, inherit: boolean, append = false) => {
    const params = new URLSearchParams();
    if (inherit) params.set("inherit_previous_tail", "true");
    if (append) params.set("append", "true");
    return httpClient.json<Run>(root + "/" + encodeURIComponent(id) + "/episodes/" + index + "/start" +
      (params.size ? "?" + params.toString() : ""), {method:"POST"});
  },
  control: (id: string, action: "confirm" | "pause" | "resume" | "cancel" | "auto" | "review", plans?: string[]) =>
    httpClient.json<Run>(root + "/" + encodeURIComponent(id) + "/" + action, { method: "POST", body: plans }),
};

export function errorText(reason: unknown) {
  return reason instanceof Error ? reason.message : "获取进度失败，请稍后重试";
}
