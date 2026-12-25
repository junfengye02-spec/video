import { useEffect, useState } from "react";
import { projectRoutes } from "../../app/routes";
import type { ShortDramaProjectResponse } from "../../domain/types";
import { httpClient } from "../../platform/http/HttpClient";
import { Button, Drawer } from "../../shared/ui";
import type { EpisodeProgress } from "./episodeBatch";
import { EpisodeShotOverview } from "./EpisodeShotOverview";
import styles from "./EpisodeShots.module.css";

export function EpisodeShots({ episode, projectId }: { episode: EpisodeProgress; projectId: string }) {
  const [snapshot, setSnapshot] = useState<ShortDramaProjectResponse>();
  const [failed, setFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  const [selected, setSelected] = useState<string>();
  const progress = episode.stage === "images" ? episode.completed : 0;
  useEffect(() => {
    const controller = new AbortController();
    setFailed(false);
    httpClient.json<ShortDramaProjectResponse>("/api/projects/" + encodeURIComponent(projectId), {
      method: "GET", signal: controller.signal,
    }).then(data => {
      if (!controller.signal.aborted) setSnapshot(data);
    }).catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [projectId, episode.stage, episode.shots, progress, retry]);

  if (failed) return <div role="alert">分镜读取失败 <Button onClick={() => setRetry(n => n + 1)}>重新加载</Button></div>;
  if (!snapshot) return <progress aria-label="读取整集分镜" />;
  const shots = snapshot.storyboard?.shots ?? [];
  if (!shots.length) return null;
  const index = shots.findIndex(shot => shot.id === selected);
  const shot = shots[index];
  const units = episode.units ?? [];
  const assets = shot && snapshot.series_bible?.assets?.filter(a => shot.asset_ids?.includes(a.id) || a.shot_ids?.includes(shot.id));
  return <>
    <EpisodeShotOverview project={snapshot} units={units} onEdit={setSelected} />
    <Drawer title={`第 ${index + 1} 镜`} open={!!shot} onClose={() => setSelected(undefined)}>
      {shot && <article className={styles.detail}>
        <p>{[shot.location || shot.scene_id, shot.recommended_duration_seconds && shot.recommended_duration_seconds + " 秒"].filter(Boolean).join(" · ")}</p>
        <h3>{shot.beat}</h3>
        {shot.shot_intent && <p>{shot.shot_intent}</p>}
        {shot.dialogue?.map((line, i) => <blockquote key={i}>{line.speaker}　{line.text}</blockquote>)}
        {shot.prompt && <section><h4>画面提示词</h4><p>{shot.prompt}</p></section>}
        {!!assets?.length && <section><h4>关联资产</h4><p>{assets.map(a => a.label).join("、")}</p></section>}
        <a href={projectRoutes.storyboard(projectId) + "?shot=" + encodeURIComponent(shot.id)}>编辑此镜</a>
        <footer>
          <Button disabled={!index} onClick={() => setSelected(shots[index-1].id)}>上一镜</Button>
          <span>{index+1} / {shots.length}</span>
          <Button disabled={index === shots.length-1} onClick={() => setSelected(shots[index+1].id)}>下一镜</Button>
        </footer>
      </article>}
    </Drawer>
  </>;
}
