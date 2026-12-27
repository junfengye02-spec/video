import { batches, type EpisodeProgress, type Run } from "./episodeBatch";

export type CurrentAction = {
  kind: "review" | "plan" | "assets" | "video" | "recheck";
  index: number;
  pid: string;
  token: string;
  label: string;
  note: string;
};

// A failed task is not authorization to re-submit. Only use the capability
// returned for this specific episode and keep it tied to the confirmation.
export function currentAction(
  run: Pick<Run, "status" | "auto" | "review_requests">,
  episode: EpisodeProgress,
  index: number,
): CurrentAction | undefined {
  const {project_id: pid, stage} = episode;
  if (!pid || ["complete", "cancelled", "draft"].includes(run.status)) return;
  if (episode.provider_wait) {
    if (stage === "videos" && episode.provider_wait === "unconfirmed") return {
      kind: "recheck", index, pid, token: "", label: "重新查询", note: "仅查询原任务，不会重新生成。",
    };
    return;
  }
  if (!["review", "running", "attention", "requests"].includes(run.status)) return;
  if (stage === "review" && !episode.task_id && episode.review_token?.trim() &&
      (!episode.error || episode.review_approved)) return {
    kind: "review", index, pid, token: episode.review_token,
    label: episode.review_approved ? "继续本集成片" : "审核通过并继续成片",
    note: episode.review_approved ? "本集方案已通过审核。" : "仅通过本集方案，其他分集仍按原设置审核。",
  };
  if (!episode.error || !["attention", "running"].includes(run.status) ||
      ["waiting_provider", "awaiting_payment"].includes(episode.task_status ?? "")) return;
  if (stage === "planning" && episode.plan_retry_key?.trim()) return {
    kind: "plan", index, pid, token: episode.plan_retry_key,
    label: run.auto && !run.review_requests ? "重试规划并继续成片" : "重试规划",
    note: "使用原剧本和模型，重新规划本集分镜与资产。",
  };
  const retryable = episode.asset_failures?.filter(f => f.retryable).length;
  if (stage === "images" && retryable && episode.asset_retry_key?.trim()) return {
    kind: "assets", index, pid, token: episode.asset_retry_key,
    label: run.auto && !run.review_requests ? "重试失败资产并继续成片" : "重试失败资产",
    note: `仅补齐 ${retryable} 张可重试的参考图，保留已完成的 ${episode.completed} 张。`,
  };
  if (stage === "videos" && episode.retryable_video && episode.video_retry_key?.trim()) return {
    kind: "video", index, pid, token: episode.video_retry_key,
    label: "重试失败单元并继续成片", note: "仅重新提交本集已确认失败的视频单元，保留成功单元。",
  };
}

export function followUp(run: Pick<Run, "auto" | "review_requests">, kind: CurrentAction["kind"]) {
  if (kind === "recheck") return "";
  if (kind === "video") return "成功后继续合成。";
  if (kind === "plan" && !run.auto) return "规划完成后等待你审核方案。";
  return run.review_requests ? "生成视频前仍需你确认。" : "随后自动生成视频并合成。";
}

export function performCurrent(id: string, item: CurrentAction): Promise<Run> {
  const {kind, pid, token} = item;
  switch (kind) {
    case "review": return batches.continueReview(id, pid, token);
    case "plan": return batches.retryPlan(id, pid, token);
    case "assets": return batches.retryAssets(id, pid, token);
    case "video": return batches.retryVideo(id, pid, token);
    case "recheck": return batches.recheck(id, pid);
  }
}
