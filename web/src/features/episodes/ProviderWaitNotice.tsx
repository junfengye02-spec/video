import { formatCnyUnits } from "../../billing/money";
import type { EpisodeProgress } from "./episodeBatch";
import styles from "./EpisodeRun.module.css";

function elapsedTime(value: number) {
  const seconds = Math.floor(value);
  return [
    seconds >= 3600 && `${Math.floor(seconds / 3600)} 小时`,
    seconds % 3600 >= 60 && `${Math.floor(seconds % 3600 / 60)} 分`,
    seconds % 60 > 0 && `${seconds % 60} 秒`,
  ].filter(Boolean).join(" ");
}

const localTime = new Intl.DateTimeFormat("zh-CN", {
  month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
});

export function ProviderWaitNotice({episode, projectHeld}: {episode: EpisodeProgress; projectHeld?: number}) {
  if (!episode.provider_wait) return null;
  const checking = episode.provider_wait === "checking";
  const positions = [...new Set(episode.provider_wait_positions?.filter(i => Number.isInteger(i) && i >= 0))];
  const elapsed = elapsedTime(episode.provider_wait_seconds ?? 0);
  const next = !checking && episode.provider_next_check_at ? Date.parse(episode.provider_next_check_at) : NaN;
  return <div className={styles.waitNotice} role="status">
    <span>
      {positions.length > 0 && <strong>视频单元 {positions.map(i => i + 1).join("、")} · </strong>}
      {episode.provider_wait_reason === "task_missing"
        ? "暂未查到上游订单，尚未确认是否受理。"
        : checking ? "正在核对已提交的任务。" : "上游订单结果尚未确认。"}
      {elapsed && `${positions.length > 1 ? "最长" : ""}已等待 ${elapsed}。`}
    </span>
    <span>
      {projectHeld !== undefined && projectHeld > 0
        ? `本项目共冻结${projectHeld >= 10000 ? " " + formatCnyUnits(projectHeld) : "部分金额"}，待核对。`
        : "费用待核对，冻结金额以钱包为准。"}
      {checking ? "正在查询原任务，不会重新生成。" : "重新查询只核对原任务，不会重新生成。"}
    </span>
    {Number.isFinite(next) && <span>{next > Date.now()
      ? <>下次自动查询 <time dateTime={episode.provider_next_check_at}>{localTime.format(next)}</time>（本地时间）</>
      : "已到自动查询时间，等待更新。"}</span>}
    {episode.provider_manual_review && <strong>等待时间较长，请联系管理员人工核对上游订单与扣费记录，确认前请勿重复提交。</strong>}
  </div>;
}
