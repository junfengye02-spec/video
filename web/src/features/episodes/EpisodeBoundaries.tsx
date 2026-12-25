import { useState } from "react";
import { ChevronDown } from "lucide-react";
import { Button } from "../../shared/ui";
import type { EpisodeProgress, Grouping } from "./episodeBatch";
import styles from "./EpisodeStudio.module.css";
import runStyles from "./EpisodeRun.module.css";

type Choice = "cut" | "merge" | "auto";

export function EpisodeBoundaries({ episode, busy, apply }: {
  episode: EpisodeProgress; busy: boolean; apply: (rules: Grouping) => void;
}) {
  const units = episode.units ?? [];
  const ids = Array.from(new Set(units.flatMap(unit => unit.shots)));
  const rules = episode.manual_groups;
  const [changes, setChanges] = useState<Record<string, Choice>>({});
  const value = (id: string) => changes[id] ??
    (rules?.force_cut_after.includes(id) ? "cut" : rules?.force_merge_after.includes(id) ? "merge" : "auto");
  if (ids.length < 2) return null;

  return <details className={runStyles.unitDetails}>
    <summary>
      <span>调整分镜组合</span>
      <ChevronDown size={14} aria-hidden />
    </summary>
    <div className={runStyles.unitList}>
      <small className={styles.helpText}>按原分镜顺序调整。跨场、锁定镜头和模型限制会在重排时校验。重排后需重新确认，当前不会生成视频。</small>
      {ids.slice(0,-1).map((id, i) => {
        const before = units.map(u => u.shots.includes(id)).lastIndexOf(true);
        const after = units.findIndex(u => u.shots.includes(ids[i+1]));
        const boundary = units[before]?.scene !== units[after]?.scene;
        return <div className={runStyles.boundary} key={id}>
          <span>镜 {i+1} → 镜 {i+2}
            <small>{boundary ? "跨场" : before === after ? "同一单元" : "分开生成"}</small>
          </span>
          <div className={runStyles.choices} role="group" aria-label={`镜 ${i+1} 与镜 ${i+2} 的分组`}>
            {([["auto","导演安排"], ["cut","切分"], ["merge","合并"]] as const).map(([key, label]) =>
              <button key={key} type="button" disabled={busy || (key === "merge" && boundary)}
                aria-pressed={value(id) === key} onClick={() => setChanges({...changes, [id]:key})}>{label}</button>
            )}
          </div>
        </div>;
      })}
      <div className={runStyles.scopeBar}>
        <Button disabled={busy} onClick={() => setChanges(Object.fromEntries(ids.map(id => [id,"auto"])))}>恢复自动</Button>
        <Button disabled={busy} variant="primary" onClick={() => apply({
          force_cut_after:ids.filter(id => value(id) === "cut"),
          force_merge_after:ids.filter(id => value(id) === "merge"),
        })}>重新规划并核对</Button>
      </div>
    </div>
  </details>;
}
