import { Box, ExternalLink, MapPin, RefreshCw, UserRound } from "lucide-react";
import { useEffect, useState } from "react";
import { mediaUrl } from "../../api/client";
import { projectRoutes } from "../../app/routes";
import type { AssetRecord, ShortDramaProjectResponse } from "../../domain/types";
import { httpClient } from "../../platform/http/HttpClient";
import { AssetImageButton } from "../../components/resources/AssetImageButton";
import { Button } from "../../shared/ui";
import type { EpisodeProgress } from "./episodeBatch";
import styles from "./EpisodeAssets.module.css";

const groups = [
  ["character", "角色", UserRound],
  ["scene", "场景", MapPin],
  ["prop", "道具", Box],
] as const;

function source(asset: AssetRecord, project: string) {
  if (asset.status && asset.status !== "ready") return null;
  return mediaUrl(asset.media_urls?.[0] ?? asset.reference_images?.[0] ?? asset.media_url, project);
}

export function EpisodeAssets({episode}: {episode: EpisodeProgress}) {
  const pid = episode.project_id;
  const [snapshot, setSnapshot] = useState<ShortDramaProjectResponse>();
  const [failed, setFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  const [missing, setMissing] = useState<string[]>([]);
  const progress = episode.stage === "images" ? episode.completed : 0;

  useEffect(() => {
    if (!pid) return;
    const controller = new AbortController();
    setFailed(false);
    httpClient.json<ShortDramaProjectResponse>("/api/projects/" + encodeURIComponent(pid), {
      method: "GET", signal: controller.signal,
    }).then(data => {
      if (controller.signal.aborted) return;
      setSnapshot(data);
      setMissing([]);
    }).catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [pid, episode.stage, progress, retry]);

  if (!pid) return <div className={styles.hint}>
    {episode.stage === "draft" ? "本集尚未开始制作，启动后从剧本提取角色、场景和道具。" :
      episode.stage === "queued" ? "本集正在排队，启动后将匹配同剧已有资产。" :
      "本集资产关联暂不可用，请刷新项目或检查制作记录。"}
  </div>;

  const assets = (snapshot?.series_bible?.assets ?? []).filter(a => a.source_type !== "video_frame");
  const shots = snapshot?.storyboard?.shots ?? [];
  const units = episode.units ?? [];
  const ready = assets.filter(a => source(a, pid) && !missing.includes(a.id)).length;

  return <section className={styles.assets} aria-label="本集资产">
    <div className={styles.bar}>
      <strong>{snapshot && !failed ? `参考图已就绪 ${ready} / ${assets.length}` : "本集资产"}</strong>
      <Button variant="ghost" icon={<RefreshCw size={13}/>} onClick={() => setRetry(n => n+1)}>刷新资产</Button>
      <a href={projectRoutes.resources(pid)}>管理本集资产 <ExternalLink size={13} aria-hidden /></a>
    </div>
    {failed ? <div role="alert" className={styles.hint}>暂时无法读取资产，请刷新重试。</div>
      : !snapshot ? <progress aria-label="读取资产库"/>
      : !assets.length ? <div className={styles.hint}>{episode.stage === "planning" ?
        "正在从剧本提取角色、场景和道具。" : "本集暂无资产，可进入资产库添加。"}</div>
      : groups.map(([kind, name, Icon]) => {
        const items = assets.filter(asset => asset.kind === kind);
        return items.length > 0 && <div key={kind} className={styles.group}>
          <h4><Icon size={14} aria-hidden />{name} · {items.length}</h4>
          <ul>{items.map(asset => {
            const src = !missing.includes(asset.id) && source(asset, pid);
            const bound = units.flatMap((unit, index) => unit.reference_ids?.includes(asset.id) ? [index+1] : []);
            const related = shots.flatMap((shot, index) => shot.asset_ids?.includes(asset.id) || asset.shot_ids?.includes(shot.id) ? [index+1] : []);
            return <li key={asset.id}>
              {src ? <AssetImageButton url={src} label={asset.label}>
                <img alt={asset.label + "参考图"} src={src} loading="lazy" width={48} height={52}
                  onError={() => setMissing(old => [...old, asset.id])} />
              </AssetImageButton> : <span className={styles.placeholder}><Icon size={18} aria-hidden /></span>}
              <div>
                <div className={styles.metaLine}>
                  <strong>{asset.label}</strong>
                  <small>{src ? episode.reused_assets?.includes(asset.id) ? "已复用" : "已就绪" :
                    missing.includes(asset.id) || (asset.status && asset.status !== "ready") ? "需检查参考图" :
                    episode.waiting_assets?.includes(asset.id) ? "等待同剧主图" : episode.stage === "images" ? "准备中" : "待配图"}</small>
                </div>
                <p>{bound.length ? "已绑定单元 " + bound.join("、") :
                  related.length ? "关联镜头 " + related.join("、") : "资产库备用"}</p>
              </div>
            </li>;
          })}</ul>
        </div>;
      })}
  </section>;
}
