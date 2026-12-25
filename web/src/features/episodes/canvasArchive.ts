import { strToU8, zipSync } from "fflate";
import type { ShortDramaProjectResponse } from "../../domain/types";

// infinite-canvas/packages/shared/src/work-archive.ts, v4. No media URLs or credentials.
export function canvasArchive({ project, series_bible: bible, storyboard }: ShortDramaProjectResponse) {
  const now = new Date().toISOString();
  function node(id: string, title: string, content: string, x: number, y: number) {
    return {
      id, type: "text", title, position: { x, y }, width: 420, height: 360,
      metadata: { content, status: "success", fontSize: 16 },
    };
  }
  const assets = bible.assets ?? [];
  const nodes = [
    node("director", "导演设定", [bible.main_arc, bible.series_prompt, bible.style_lock].filter(Boolean).join("\n"), 0, 0),
    ...assets.map((asset, i) => node(`asset-${asset.id}`, asset.label, asset.prompt || asset.description || "", 500, i * 440)),
    ...storyboard.shots.map((shot, i) => node(`shot-${shot.id}`, `镜头 ${i + 1}`, [shot.beat, shot.prompt].join("\n\n"), 1000, i * 440)),
  ];
  const connections = assets.flatMap((asset, i) => [
    { id: `d-${i}`, fromNodeId: "director", toNodeId: `asset-${asset.id}` },
    ...storyboard.shots.filter((shot) => asset.shot_ids?.includes(shot.id)).map((shot, j) => ({
      id: `s-${i}-${j}`, fromNodeId: `asset-${asset.id}`, toNodeId: `shot-${shot.id}`,
    })),
  ]);
  const entry = {
    kind: "canvas", threads: [], activeThreadId: null,
    preferences: { viewport: { x: 40, y: 60, k: 0.65 }, backgroundMode: "dots", showImageInfo: true },
    document: {
      schemaVersion: 1, id: project.id, title: project.title, createdAt: now, updatedAt: now, nodes, connections,
    },
  };
  const data = { app: "infinite-canvas", version: 4, entries: [entry], files: [] };
  return zipSync({ "works.json": strToU8(JSON.stringify(data)) });
}
