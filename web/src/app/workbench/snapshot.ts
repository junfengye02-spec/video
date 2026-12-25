import { defaultVideoModel } from "../../features/generation/defaults";
import type {
  AssetRecord,
  ContinuityPlan,
  ProjectType,
  RenderReport,
  ShortDramaProjectResponse,
  Shot,
} from "../../domain/types";
import type { LocalMediaRef } from "../../localdb/types";

function isLocalMediaRef(value: string | null | undefined): value is string {
  return typeof value === "string" && value.startsWith("local://media/");
}

function isRemoteMediaSource(value: string | null | undefined): value is string {
  return typeof value === "string" && value.trim().length > 0 && !isLocalMediaRef(value);
}

export function collectRemoteMediaSourcePaths(
  snapshot: ShortDramaProjectResponse,
): string[] {
  const sources = new Set<string>();
  const add = (value: string | null | undefined) => {
    if (isRemoteMediaSource(value)) sources.add(value);
  };

  for (const asset of snapshot.series_bible.assets ?? []) {
    asset.reference_images.forEach(add);
    asset.media_urls?.forEach(add);
  }
  for (const shot of snapshot.storyboard.shots) {
    add(shot.output_path ?? shot.output_url);
  }
  for (const output of snapshot.render_report?.outputs ?? []) {
    add(output.path);
    add(output.media_url);
  }
  add(snapshot.final_path);
  return Array.from(sources).sort();
}

function applyMediaListOverlays(
  values: string[] | undefined,
  overlays: ReadonlyMap<string, LocalMediaRef>,
): string[] | undefined {
  return values?.map((value) => overlays.get(value) ?? value);
}

export function applyCommittedMediaOverlays(
  snapshot: ShortDramaProjectResponse,
  overlays: ReadonlyMap<string, LocalMediaRef>,
): ShortDramaProjectResponse {
  return {
    ...snapshot,
    series_bible: {
      ...snapshot.series_bible,
      assets: snapshot.series_bible.assets?.map((asset) => ({
        ...asset,
        reference_images: applyMediaListOverlays(asset.reference_images, overlays) ?? [],
        media_urls: applyMediaListOverlays(asset.media_urls, overlays),
      })),
    },
    storyboard: {
      ...snapshot.storyboard,
      shots: snapshot.storyboard.shots.map((shot) => {
        const activeSource = shot.output_path ?? shot.output_url;
        const localRef = isRemoteMediaSource(activeSource)
          ? overlays.get(activeSource)
          : undefined;
        return localRef ? { ...shot, output_path: localRef, output_url: activeSource } : shot;
      }),
    },
    final_path: isRemoteMediaSource(snapshot.final_path)
      ? overlays.get(snapshot.final_path) ?? snapshot.final_path
      : snapshot.final_path,
  };
}

function mergeCompatibleMediaList(
  authoritative: string[] | undefined,
  current: string[] | undefined,
): string[] | undefined {
  if (!authoritative || !current) return authoritative;
  return authoritative.map((value, index) => (
    isLocalMediaRef(current[index]) ? current[index] : value
  ));
}

function mergeAssetMedia(
  authoritative: AssetRecord,
  current: AssetRecord | undefined,
): AssetRecord {
  if (!current || current.version !== authoritative.version) return authoritative;
  return {
    ...authoritative,
    reference_images: mergeCompatibleMediaList(
      authoritative.reference_images,
      current.reference_images,
    ) ?? [],
    media_urls: mergeCompatibleMediaList(authoritative.media_urls, current.media_urls),
  };
}

function renderSources(report: RenderReport | null | undefined): Set<string> {
  return new Set(
    (report?.outputs ?? []).flatMap((output) => (
      output.media_url ? [output.path, output.media_url] : [output.path]
    )),
  );
}

function finalRenderIdentityMatches(
  authoritative: ShortDramaProjectResponse,
  current: ShortDramaProjectResponse,
): boolean {
  if (!isLocalMediaRef(current.final_path)) return false;
  const currentSources = renderSources(current.render_report);
  const authoritativeSources = renderSources(authoritative.render_report);
  if (authoritative.final_path && currentSources.has(authoritative.final_path)) return true;
  return Array.from(authoritativeSources).some((source) => currentSources.has(source));
}

export function replaceShotInSnapshot(
  snapshot: ShortDramaProjectResponse,
  shot: Shot,
): ShortDramaProjectResponse {
  return {
    ...snapshot,
    storyboard: {
      ...snapshot.storyboard,
      shots: snapshot.storyboard.shots.map((item) => (item.id === shot.id ? shot : item)),
    },
  };
}

export function mergeAuthoritativeMediaOverlays(
  authoritative: ShortDramaProjectResponse,
  current: ShortDramaProjectResponse,
): ShortDramaProjectResponse {
  const currentShots = new Map(current.storyboard.shots.map((shot) => [shot.id, shot]));
  const currentAssets = new Map((current.series_bible.assets ?? []).map((asset) => [asset.id, asset]));

  return {
    ...authoritative,
    series_bible: {
      ...authoritative.series_bible,
      assets: authoritative.series_bible.assets?.map((asset) => (
        mergeAssetMedia(asset, currentAssets.get(asset.id))
      )),
    },
    storyboard: {
      ...authoritative.storyboard,
      shots: authoritative.storyboard.shots.map((shot) => {
        const currentShot = currentShots.get(shot.id);
        const compatible = currentShot?.version === shot.version
          && isLocalMediaRef(currentShot.output_path)
          && Boolean(shot.output_path || shot.output_url);
        return compatible
          ? {
              ...shot,
              output_path: currentShot.output_path,
              output_url: shot.output_path ?? shot.output_url,
            }
          : shot;
      }),
    },
    final_path: finalRenderIdentityMatches(authoritative, current)
      ? current.final_path
      : authoritative.final_path,
  };
}

export function emptyContinuityPlan(projectType: ProjectType): ContinuityPlan {
  return {
    project_type: projectType,
    active_episode_number: projectType === "single_video" ? null : 1,
    series_bible: {
      worldview: "",
      main_arc: "",
      style_lock: "",
      visual_rules: "",
      series_prompt: "",
      taboos: [],
      locations: [],
      props: [],
      relationship_map: [],
    },
    episodes: [],
    story_state: {
      character_knowledge: [],
      relationship_changes: [],
      active_foreshadowing: [],
      resolved_foreshadowing: [],
      prop_state: [],
      character_status: [],
      current_locations: [],
    },
    sound: {
      narration: "",
      dialogue: "",
      ambience: "",
      music_direction: "",
      prompt: "",
      storyboard_prompt_integration: false,
    },
    generation_preferences: {
      image_model: "gpt-image-2",
      video_model: defaultVideoModel,
      image_size: "auto",
      image_quality: "standard",
      aspect_ratio: "16:9",
    },
  };
}
