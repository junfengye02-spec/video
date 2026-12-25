import { httpClient } from "../../platform/http/HttpClient";

export interface CleanupSettings {
  enabled: boolean;
  model: string;
}

const path = "/api/script-cleanup/settings";

export function getCleanupSettings(signal?: AbortSignal) {
  return httpClient.json<CleanupSettings>(path, { method: "GET", signal });
}

export function saveCleanupSettings(body: CleanupSettings) {
  return httpClient.json<CleanupSettings>(path, { method: "PUT", body });
}
