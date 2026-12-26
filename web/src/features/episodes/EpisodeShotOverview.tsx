import { AlertCircle, List, ChevronRight, Image as ImageIcon, Search, X } from "lucide-react";
import { useMemo, useState } from "react";
import { mediaUrl } from "../../api/client";
import type {
  AssetRecord,
  ShortDramaProjectResponse,
  Shot,
} from "../../domain/types";
import type { Unit } from "./episodeBatch";
import styles from "./EpisodeShotOverview.module.css";

interface Props {
  project: ShortDramaProjectResponse;
  units: Unit[];
  onEdit?: (shotId: string) => void;
}

interface RefImageInfo {
  assetId: string;
  src: string;
  label: string;
  kindLabel: string;
}

interface ShotEntry {
  shot: Shot;
  additionalUnits: number[];
  numberLabel: string;
  actionText: string;
  durationSec: number | null;
  timeRange: string | null;
  unit: Unit | null;
  unitIndex: number;
  refImage: RefImageInfo | null;
  issues: string[];
  searchBlob: string;
}

interface UnitGroup {
  key: string;
  unit: Unit | null;
  unitIndex: number;
  predecessorIndex: number;
  shots: ShotEntry[];
}

interface SceneGroup {
  key: string;
  sceneId: string;
  title: string;
  totalDurationSec: number;
  hasDuration: boolean;
  shotCount: number;
  unitGroups: UnitGroup[];
}

const KIND_LABELS: Record<AssetRecord["kind"], string> = {
  character: "角色",
  scene: "场景",
  prop: "道具",
};

const SHOT_SIZE_LABELS: Record<string, string> = {
  extreme_wide: "大远景",
  wide: "远景",
  medium_wide: "中远景",
  medium: "中景",
  medium_close: "中近景",
  close_up: "近景",
  extreme_close_up: "特写",
  over_shoulder: "过肩",
  insert: "插入",
  establishing: "定场",
};

function formatNumber(index: number): string {
  return String(index + 1).padStart(2, "0");
}

function formatSeconds(value: number): string {
  return Number.isInteger(value) ? `${value} 秒` : `${value.toFixed(1)} 秒`;
}

function formatTimecode(totalSeconds: number): string {
  const safe = Math.max(0, Math.round(totalSeconds * 100) / 100);
  const minutes = Math.floor(safe / 60);
  const seconds = Number((safe % 60).toFixed(2));
  return `${String(minutes).padStart(2, "0")}:${seconds < 10 ? "0" : ""}${seconds}`;
}

function resolveAssetImage(asset: AssetRecord, projectId: string): string | null {
  if (asset.source_type === "video_frame") return null;
  if (asset.status && asset.status !== "ready") return null;
  const candidate =
    asset.media_urls?.[0] ?? asset.reference_images?.[0] ?? asset.media_url;
  return mediaUrl(candidate, projectId);
}

function pickRefImage(
  shot: Shot,
  assets: AssetRecord[],
  assetById: Map<string, AssetRecord>,
  projectId: string,
): RefImageInfo | null {
  const seen = new Set<string>();
  const candidates: AssetRecord[] = [];

  for (const id of shot.asset_ids ?? []) {
    const asset = assetById.get(id);
    if (asset && !seen.has(asset.id)) {
      seen.add(asset.id);
      candidates.push(asset);
    }
  }
  for (const asset of assets) {
    if (!seen.has(asset.id)) {
      seen.add(asset.id);
      candidates.push(asset);
    }
  }

  for (const asset of candidates) {
    const src = resolveAssetImage(asset, projectId);
    if (src) {
      return {
        assetId: asset.id,
        src,
        label: asset.label,
        kindLabel: KIND_LABELS[asset.kind] ?? "参考",
      };
    }
  }
  return null;
}

function getActionText(shot: Shot): string {
  const beat = shot.beat?.trim();
  if (beat) return beat;
  const prompt = shot.prompt?.trim();
  if (prompt) return prompt;
  return "未填写动作";
}

function buildIssueMap(project: ShortDramaProjectResponse): Map<string, string[]> {
  const issuesByShot = new Map<string, Set<string>>();
  const addIssue = (shotId: string | null | undefined, message: string) => {
    if (!shotId || !message.trim()) return;
    let bucket = issuesByShot.get(shotId);
    if (!bucket) {
      bucket = new Set();
      issuesByShot.set(shotId, bucket);
    }
    bucket.add(message.trim());
  };

  for (const issue of project.storyboard?.review_issues ?? []) {
    if (issue.severity === "error" || issue.severity === "warning") {
      addIssue(issue.shot_id, issue.message);
    }
  }

  for (const shot of project.storyboard?.shots ?? []) {
    if (shot.status === "failed") addIssue(shot.id, "生成失败");
    else if (shot.status === "stale") addIssue(shot.id, "内容已改，待更新");
  }

  const execution = project.generation_execution;
  if (execution?.generation_units?.length) {
    const activeIds = new Set(execution.active_generation_unit_ids ?? []);
    for (const unit of execution.generation_units) {
      const isCurrent =
        unit.active === true
        || (unit.active !== false && (activeIds.size === 0 || activeIds.has(unit.id)));
      if (isCurrent && unit.status === "failed") {
        for (const shotId of unit.source_shot_ids ?? []) {
          addIssue(shotId, "视频单元生成失败");
        }
      }
    }
  }

  const result = new Map<string, string[]>();
  for (const [shotId, messages] of issuesByShot) {
    result.set(shotId, [...messages]);
  }
  return result;
}

function buildShotEntries(
  project: ShortDramaProjectResponse,
  units: Unit[],
): ShotEntry[] {
  const shots = project.storyboard?.shots ?? [];
  const assets = project.series_bible?.assets ?? [];
  const issuesByShot = buildIssueMap(project);
  const linked = new Map<string, AssetRecord[]>();
  for (const asset of assets) {
    for (const id of asset.shot_ids ?? []) {
      const related = linked.get(id) ?? [];
      related.push(asset);
      linked.set(id, related);
    }
  }
  const projectId = project.project.id;
  const assetById = new Map(assets.map((asset) => [asset.id, asset]));

  const unitByShotId = new Map<string, number[]>();
  units.forEach((unit, unitIndex) => {
    for (const shotId of new Set(unit.shots)) {
      const indices = unitByShotId.get(shotId) ?? [];
      indices.push(unitIndex);
      unitByShotId.set(shotId, indices);
    }
  });

  let cursor: number | null = 0;
  return shots.map((shot, globalIndex) => {
    const rawDuration = shot.recommended_duration_seconds;
    const durationSec =
      typeof rawDuration === "number" && Number.isFinite(rawDuration) && rawDuration > 0
        ? rawDuration
        : null;
    const timeRange =
      durationSec !== null && cursor !== null
        ? `${formatTimecode(cursor)}–${formatTimecode(cursor + durationSec)}`
        : null;
    cursor = durationSec !== null && cursor !== null ? cursor + durationSec : null;

    const [unitIndex = -1, ...additionalUnits] = unitByShotId.get(shot.id) ?? [];
    const unit = units[unitIndex] ?? null;
    const numberLabel = formatNumber(globalIndex);
    const actionText = getActionText(shot);
    const dialogueText = (shot.dialogue ?? [])
      .map((line) => `${line.speaker} ${line.text}`)
      .join(" ");

    const searchBlob = [
      numberLabel,
      String(globalIndex + 1),
      `镜头${globalIndex + 1}`,
      actionText,
      shot.prompt,
      shot.location,
      shot.scene_id,
      ...(shot.characters ?? []),
      ...(shot.props ?? []),
      dialogueText,
      shot.round_id,
      shot.staging?.start_state,
      shot.staging?.end_state,
      ...(shot.staging?.visible_characters ?? []),
      ...(unitByShotId.get(shot.id) ?? []).map(i => `单元${i + 1} 单元 ${i + 1} 单元 ${formatNumber(i)}`),
    ]
      .filter(Boolean)
      .join(" ")
      .toLowerCase();

    return {
      shot,
      additionalUnits,
      numberLabel,
      actionText,
      durationSec,
      timeRange,
      unit,
      unitIndex,
      refImage: pickRefImage(shot, linked.get(shot.id) ?? [], assetById, projectId),
      issues: issuesByShot.get(shot.id) ?? [],
      searchBlob,
    };
  });
}

function groupBySceneAndUnit(entries: ShotEntry[], units: Unit[]): SceneGroup[] {
  const unitIndexById = new Map(units.map((unit, idx) => [unit.id, idx]));
  const groups: SceneGroup[] = [];

  for (const entry of entries) {
    const location = entry.shot.location?.trim();
    const sceneId = entry.shot.scene_id?.trim() || location || "__unassigned__";
    let currentScene = groups[groups.length - 1];

    if (!currentScene || currentScene.sceneId !== sceneId) {
      const title =
        location || (sceneId !== "__unassigned__" ? sceneId : "未标场景");
      currentScene = {
        key: `${sceneId}-${groups.length}`,
        sceneId,
        title,
        totalDurationSec: 0,
        hasDuration: true,
        shotCount: 0,
        unitGroups: [],
      };
      groups.push(currentScene);
    } else if (location && currentScene.title === sceneId) {
      currentScene.title = location;
    }

    currentScene.shotCount += 1;
    if (entry.durationSec !== null) {
      currentScene.totalDurationSec += entry.durationSec;
    } else currentScene.hasDuration = false;

    const unitId = entry.unit?.id ?? null;
    let currentUnitGroup =
      currentScene.unitGroups[currentScene.unitGroups.length - 1];

    if (!currentUnitGroup || (currentUnitGroup.unit?.id ?? null) !== unitId) {
      const predecessorIndex = entry.unit?.predecessor
        ? (unitIndexById.get(entry.unit.predecessor) ?? -1)
        : -1;
      currentUnitGroup = {
        key: `${unitId ?? "none"}-${currentScene.unitGroups.length}`,
        unit: entry.unit,
        unitIndex: entry.unitIndex,
        predecessorIndex,
        shots: [],
      };
      currentScene.unitGroups.push(currentUnitGroup);
    }
    currentUnitGroup.shots.push(entry);
  }

  return groups;
}

export function EpisodeShotOverview({ project, units, onEdit }: Props) {
  const [compact, setCompact] = useState(project.storyboard.shots.length >= 20);
  const [issuesOnly, setIssuesOnly] = useState(false);
  const [query, setQuery] = useState("");
  const [brokenImages, setBrokenImages] = useState<Record<string, boolean>>({});

  const entries = useMemo(
    () => buildShotEntries(project, units),
    [project, units],
  );

  const issueShotCount = useMemo(
    () => entries.filter((entry) => entry.issues.length > 0).length,
    [entries],
  );
  const activeIssuesOnly = issuesOnly && issueShotCount > 0;
  const normalizedQuery = query.trim().toLowerCase();
  const isFiltered = Boolean(normalizedQuery) || activeIssuesOnly;
  const sceneGroups = useMemo(
    () => groupBySceneAndUnit(entries, units),
    [entries, units],
  );
  const visibleScenes = useMemo(
    () => !isFiltered ? sceneGroups : sceneGroups.flatMap(scene => {
      const unitGroups = scene.unitGroups.map(group => ({...group,
        shots: group.shots.filter(entry =>
          (!normalizedQuery || entry.searchBlob.includes(normalizedQuery))
          && (!activeIssuesOnly || entry.issues.length > 0)),
      })).filter(group => group.shots.length);
      const shotCount = unitGroups.reduce((sum, group) => sum + group.shots.length, 0);
      return shotCount ? [{...scene, unitGroups, shotCount, hasDuration: false}] : [];
    }), [sceneGroups, normalizedQuery, activeIssuesOnly, isFiltered],
  );

  const totalShotSeconds = useMemo(
    () => entries.some(item => item.durationSec === null) ? 0 : entries.reduce((sum, item) => sum + (item.durationSec ?? 0), 0),
    [entries],
  );

  const totalUnitTimeline = useMemo(
    () => units.some(unit => !unit.timeline) || entries.some(item => !item.unit) ? 0 : units.reduce((sum, unit) => sum + (Number.isFinite(unit.timeline) ? unit.timeline : 0), 0),
    [units, entries],
  );

  const hasUnits = units.length > 0;
  const totalCount = entries.length;
  const visibleCount = visibleScenes.reduce((sum, scene) => sum + scene.shotCount, 0);

  const markImageBroken = (src: string) => {
    setBrokenImages((prev) => (prev[src] ? prev : { ...prev, [src]: true }));
  };

  if (!totalCount) {
    return (
      <section className={styles.root} aria-label="整集分镜总览">
        <div className={styles.emptyState}>
          <p className={styles.emptyTitle}>本集暂无分镜</p>
          <p className={styles.emptyHint}>拆解剧本后，所有镜头会按场景与视频单元在这里集中展示。</p>
        </div>
      </section>
    );
  }

  return (
    <section className={styles.root} aria-label="整集分镜总览">
      <header className={styles.header}>
        <div className={styles.summary}>
          <h2 className={styles.title}>整集分镜总览</h2>
          <div className={styles.metrics}>
            <span>
              {isFiltered ? `${visibleCount} / ${totalCount}` : totalCount} 镜
            </span>
            {hasUnits && <span>{units.length} 个单元</span>}
            {issueShotCount > 0 && (
              <span className={styles.issueMetric}>{issueShotCount} 镜异常</span>
            )}
            {totalUnitTimeline > 0 ? (
              <span>约 {formatSeconds(totalUnitTimeline)}</span>
            ) : totalShotSeconds > 0 ? (
              <span>约 {formatSeconds(totalShotSeconds)}</span>
            ) : null}
          </div>
        </div>

        <div role="search" className={styles.tools}>
          {issueShotCount > 0 && (
            <button
              type="button"
              className={styles.issueToggle}
              aria-pressed={activeIssuesOnly}
              onClick={() => setIssuesOnly((value) => !value)}
            >
              <AlertCircle size={14} aria-hidden="true" />
              只看异常
            </button>
          )}
          <button type="button" className={styles.density} aria-pressed={compact}
            onClick={() => setCompact(value => !value)}><List size={15} aria-hidden />紧凑</button>
          <div className={styles.search}>
          <Search size={14} className={styles.searchIcon} aria-hidden="true" />
          <input
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="搜索镜号、动作、对白、角色"
            aria-label="搜索分镜"
          />
          {query && (
            <button
              type="button"
              className={styles.clearBtn}
              onClick={() => setQuery("")}
              aria-label="清除搜索"
            >
              <X size={14} aria-hidden="true" />
            </button>
          )}
          </div>
        </div>
      </header>

      {visibleCount === 0 ? (
        <div className={styles.emptyState}>
          <p className={styles.emptyTitle}>未找到匹配的分镜</p>
          <button
            type="button"
            className={styles.resetButton}
            onClick={() => { setQuery(""); setIssuesOnly(false); }}
          >
            清除筛选
          </button>
        </div>
      ) : (
        <div className={styles.scenes} data-compact={compact}>
          {visibleScenes.map((scene) => (
            <section
              key={scene.key}
              className={styles.sceneGroup}
              aria-label={`场景 ${scene.title}`}
            >
              <div className={styles.sceneHeader}>
                <h3 className={styles.sceneTitle}>{scene.title}</h3>
                <span className={styles.sceneMeta}>
                  {isFiltered && "匹配 "}{scene.shotCount} 镜
                  {scene.hasDuration ? ` · ${formatSeconds(scene.totalDurationSec)}` : ""}
                </span>
              </div>

              {scene.unitGroups.map((group) => {
                const showUnitHeader = hasUnits && group.unit !== null;
                const unitLabel =
                  group.unit && group.unitIndex >= 0
                    ? `单元 ${formatNumber(group.unitIndex)}`
                    : null;
                const dependencyText =
                  group.unit?.predecessor
                    ? group.unit.inherit_tail === false
                      ? "按序生成 · 独立起幅"
                      : group.predecessorIndex >= 0
                      ? `承接单元 ${formatNumber(group.predecessorIndex)} 尾帧`
                      : "承接前序尾帧"
                    : "独立开场";

                return (
                  <div key={group.key} className={styles.unitGroup}>
                    {showUnitHeader && group.unit && (
                      <div className={styles.unitHeader}>
                        <span className={styles.unitName}>{unitLabel}</span>
                        <span className={styles.unitMeta}>
                          {group.unit.timeline > 0 ? "采用 " + formatSeconds(group.unit.timeline) : "时长待定"}
                          {group.unit.requested > 0 && group.unit.requested !== group.unit.timeline
                            ? ` / 请求 ${formatSeconds(group.unit.requested)}`
                            : ""}
                        </span>
                        <span className={styles.unitMeta}>{dependencyText}</span>
                      </div>
                    )}

                    {!showUnitHeader && hasUnits && (
                      <div className={styles.unitHeader}>
                        <span className={styles.unitUnassigned}>未分配视频单元</span>
                      </div>
                    )}

                    <ol className={styles.shotList}>
                      {group.shots.map((entry) => {
                        const { shot, refImage } = entry;
                        const imageOk = refImage && !brokenImages[refImage.src];
                        const shotSizeText = shot.shot_language?.shot_size
                          ? SHOT_SIZE_LABELS[shot.shot_language.shot_size]
                          : null;
                        const dialogue = shot.dialogue ?? [];
                        const inlineMeta = [
                          shotSizeText,
                          shot.characters?.length ? shot.characters.join("、") : null,
                        ].filter(Boolean);

                        const rowBody = (
                          <>
                            <span
                              className={styles.thumbWrap}
                              title={
                                imageOk
                                  ? `${refImage.kindLabel}参考图：${refImage.label}（非生成视频）`
                                  : "暂无参考图"
                              }
                            >
                              {imageOk && !compact ? (
                                <img
                                  src={refImage.src}
                                  alt={`${refImage.label}参考图（非生成视频）`}
                                  className={styles.thumb}
                                  loading="lazy"
                                  draggable={false}
                                  onError={() => markImageBroken(refImage.src)}
                                />
                              ) : (
                                <span className={styles.thumbFallback} aria-hidden="true">
                                  <ImageIcon size={15} />
                                </span>
                              )}
                              {imageOk && (
                                <span className={styles.refTag}>参考</span>
                              )}
                            </span>

                            <span className={styles.indexCol}>
                              <span className={styles.shotNumber}>
                                {entry.numberLabel}
                              </span>
                            </span>

                            <span className={styles.contentCol}>
                              <span className={styles.actionLine}>
                                {entry.actionText}
                              </span>

                              {!compact && shot.staging && (shot.staging.start_state || shot.staging.end_state) && (
                                <span className={styles.staging}>
                                  {[shot.staging.start_state, shot.staging.end_state].filter(Boolean).join(" → ")}
                                  {!!shot.staging.silent_characters?.length && (
                                    <> · {shot.staging.silent_characters.join("、")}全镜静默</>
                                  )}
                                </span>
                              )}
                              {dialogue.length > 0 && (
                                <span className={styles.dialogueList}>
                                  {dialogue.map((line, lineIdx) => (
                                    <span key={lineIdx} className={styles.dialogueLine}>
                                      <span className={styles.speaker}>
                                        {line.speaker}
                                        {line.voice_kind && line.voice_kind !== "onscreen"
                                          ? " · " + ({ inner: "心声", narration: "旁白", offscreen: "画外音" }[line.voice_kind])
                                          : ""}
                                      </span>
                                      <span className={styles.utterance}>
                                        「{line.text}」
                                      </span>
                                    </span>
                                  ))}
                                </span>
                              )}

                              {entry.issues.length > 0 && (
                                <span className={styles.issueLine}>
                                  <AlertCircle size={13} aria-hidden="true" />
                                  <span>{entry.issues.join("；")}</span>
                                </span>
                              )}
                              {entry.additionalUnits.length > 0 && (
                                <span className={styles.unitInline}>跨单元 { [entry.unitIndex, ...entry.additionalUnits].map(formatNumber).join("、") }</span>
                              )}
                              {inlineMeta.length > 0 && (
                                <span className={styles.metaLine}>
                                  {inlineMeta.join(" · ")}
                                </span>
                              )}
                            </span>

                            <span className={styles.timingCol}>
                              {entry.durationSec !== null ? (
                                <span className={styles.duration}>
                                  {formatSeconds(entry.durationSec)}
                                </span>
                              ) : (
                                <span className={styles.durationMuted}>未定</span>
                              )}
                              {entry.timeRange && (
                                <span className={styles.timeRange}>
                                  {entry.timeRange}
                                </span>
                              )}

                            </span>

                            {onEdit && (
                              <span className={styles.chevron} aria-hidden="true">
                                <ChevronRight size={15} />
                              </span>
                            )}
                          </>
                        );

                        return (
                          <li key={shot.id} className={styles.shotItem}>
                            {onEdit ? (
                              <button
                                type="button"
                                className={`${styles.shotRow} ${styles.interactive}`}
                                onClick={() => onEdit(shot.id)}
                                aria-label={`查看镜头 ${entry.numberLabel}：${entry.actionText}`}
                              >
                                {rowBody}
                              </button>
                            ) : (
                              <div className={styles.shotRow}>{rowBody}</div>
                            )}
                          </li>
                        );
                      })}
                    </ol>
                  </div>
                );
              })}
            </section>
          ))}
        </div>
      )}
    </section>
  );
}
