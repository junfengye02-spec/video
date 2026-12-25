import { useEffect, useState } from "react";
import { getCleanupSettings, saveCleanupSettings, type CleanupSettings } from "../../features/admin/scriptCleanup";
import { generationService } from "../../features/generation/GenerationService";
import { ApiError } from "../../platform/http/HttpClient";
import { Button, SelectMenu } from "../../shared/ui";
import styles from "./VideoModelAdminPage.module.css";

export function ScriptCleanupPanel() {
  const [saved, setSaved] = useState<CleanupSettings>();
  const [draft, setDraft] = useState<CleanupSettings>();
  const [models, setModels] = useState<string[]>([]);
  const [attempt, setAttempt] = useState(0);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    setLoading(true);
    setError("");
    setSuccess(false);
    void Promise.all([
      getCleanupSettings(signal),
      generationService.listModels("text").then(result => result.models).catch(() => []),
    ]).then(([settings, choices]) => {
      if (signal.aborted) return;
      setSaved(settings);
      setDraft(settings);
      setModels(choices);
    }).catch(() => {
      if (!signal.aborted) setError("无法读取全站清洗设置。");
    }).finally(() => {
      if (!signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [attempt]);

  function edit(settings: CleanupSettings) {
    setDraft(settings);
    setError("");
    setSuccess(false);
  }

  const changed = draft && saved && (draft.enabled !== saved.enabled || draft.model !== saved.model);
  const canSave = changed && (models.includes(draft.model) || (!draft.enabled && draft.model === saved.model));
  async function save() {
    if (!draft || !canSave || saving || loading) return;
    setSaving(true);
    setError("");
    try {
      const settings = await saveCleanupSettings(draft);
      setSaved(settings);
      setDraft(settings);
      setSuccess(true);
    } catch (err) {
      setError(err instanceof ApiError && err.status === 422
        ? "模型已不可用，请刷新目录后重新选择。" : "清洗设置保存失败，请稍后重试。");
    } finally {
      setSaving(false);
    }
  }

  return <section className={styles.cleanup} aria-labelledby="cleanup-title">
    <div>
      <h2 id="cleanup-title">剧本清洗</h2>
      <p>全站默认设置，仅对之后新建的项目生效。启用后，清洗剧本会调用文本模型并可能产生费用。</p>
    </div>
    {loading ? <p role="status">正在读取清洗设置…</p> : <>
      {draft && <div className={styles.cleanupFields}>
        <label>
          <input type="checkbox" checked={draft.enabled} disabled={saving}
            onChange={event => edit({ ...draft, enabled: event.target.checked })} />
          默认启用剧本清洗
        </label>
        <SelectMenu label="清洗模型" value={draft.model} disabled={saving || !models.length}
          options={(models.includes(draft.model) ? models : [draft.model, ...models]).map(model => ({
            label: model, value: model, disabled: !models.includes(model),
          }))}
          onValueChange={model => edit({ ...draft, model })} />
        <Button variant="secondary" disabled={!canSave || saving} loading={saving} onClick={() => void save()}>
          保存清洗设置
        </Button>
      </div>}
      {draft && !models.includes(draft.model) && (
        <p>{models.length ? "当前模型已不在文本目录中。" : "无法读取文本模型目录，仍可关闭已启用的清洗。"}</p>
      )}
      {error && <p role="alert">{error}</p>}
      {success && <p role="status">全站清洗设置已保存。</p>}
      {(!draft || !models.includes(draft.model) || error) &&
        <Button variant="ghost" disabled={saving} onClick={() => setAttempt(value => value + 1)}>刷新清洗设置</Button>}
    </>}
  </section>;
}
