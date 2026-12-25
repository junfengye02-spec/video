import { defaultVideoModel, defaultTextModel } from "../generation/defaults";
export const defaultsKey = "mise.episode.models.v1";
export const initialModels = {text:defaultTextModel, image:"gpt-image-2", video:defaultVideoModel};
export function readModels() {
  try {
    const stored = JSON.parse(localStorage.getItem(defaultsKey) ?? "{}");
    const result = {...initialModels};
    for (const key of Object.keys(result) as (keyof typeof result)[]) {
      if (typeof stored?.[key] === "string" && stored[key].trim()) result[key] = stored[key];
    }
    return result;
  } catch { return initialModels; }
}
