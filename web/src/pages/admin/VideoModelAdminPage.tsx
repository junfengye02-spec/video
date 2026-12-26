import {
  AlertTriangle,
  CheckCircle2,
  Clock3,
  RefreshCw,
  Save,
  Search,
  Trash2,
  Video,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { AuthRequestError } from "../../auth/api";
import {
  deleteAdminVideoModelDuration,
  listAdminVideoModels,
  updateAdminVideoModelDuration,
  type AdminVideoModelCatalog,
  type DurationMode,
  type DurationRule,
  type Operation,
  type OperationRule,
  type AdminVideoModelDurationItem,
} from "../../features/admin/videoModels";
import { detectLocale, getStrings } from "../../i18n";
import { Button, Dialog } from "../../shared/ui";
import { ScriptCleanupPanel } from "./ScriptCleanupPanel";
import styles from "./VideoModelAdminPage.module.css";

interface PendingChange {
  item: AdminVideoModelDurationItem;
  rule: ParsedRule;
  draft: Draft;
  reason: string;
}

interface PendingDelete {
  item: AdminVideoModelDurationItem;
  reason: string;
}

function durationFromText(value: string): number | null {
  if (!value.trim()) return null;
  const duration = Number(value);
  return Number.isFinite(duration) && duration > 0 ? duration : null;
}

type Scope = "base" | Operation;
const scopes: Scope[] = ["base", "text_to_video", "image_to_video", "first_last_frame_to_video", "extend"];
type ParsedRule = DurationRule & { call_duration_seconds: number };
type Draft = {
  scope: Scope; mode: DurationMode; fixed: string; values: string;
  minimum: string; maximum: string; step: string;
  verification: OperationRule["verification_status"]; shots: string; refs: string;
  startFrame: boolean; endFrame: boolean; multi: boolean;
};

const lumenStitch = "lumen-h3-30s-stitch";

function initialDraft(item: AdminVideoModelDurationItem, scope: Scope = "base"): Draft {
  const operation = scope === "base" ? undefined : item.operation_rules?.[scope];
  const rule = operation ?? item;
  return {
    scope, mode: rule.duration_mode ?? "fixed",
    fixed: String(rule.call_duration_seconds ?? ""), values: rule.supported_duration_seconds?.join(", ") ?? "",
    minimum: String(rule.min_duration_seconds ?? ""), maximum: String(rule.max_duration_seconds ?? ""),
    step: String(rule.step_duration_seconds ?? 1),
    verification: operation?.verification_status ?? "pending",
    shots: String(operation?.max_narrative_beats_per_unit ?? ""), refs: String(operation?.max_reference_images ?? ""),
    startFrame: operation?.supports_start_frame ?? (["muse-video-2.0", "MiniMax H3", lumenStitch].includes(item.model_id) && scope === "image_to_video"),
    endFrame: !!operation?.supports_end_frame,
    multi: operation?.supports_multi_shot_prompt ?? true,
  };
}

function parsedRule(draft: Draft): ParsedRule | null {
  const { mode, minimum, maximum, step, values } = draft;
  if (draft.scope !== "base" && [draft.shots, draft.refs].some(value =>
      value && (!Number.isInteger(+value) || +value < 1))) return null;
  if (mode === "flexible") {
    if (![minimum, maximum, step].every(durationFromText) || +minimum > +maximum) return null;
    return { duration_mode: mode, min_duration_seconds: +minimum, max_duration_seconds: +maximum,
      step_duration_seconds: +step, call_duration_seconds: +maximum };
  }
  if (mode === "supported_values") {
    const entries = values.split(/[,，]/);
    if (!entries.every(durationFromText)) return null;
    const durations = [...new Set(entries.map(Number))].sort((a, b) => a - b);
    return { duration_mode: mode, supported_duration_seconds: durations, call_duration_seconds: Math.max(...durations) };
  }
  const seconds = durationFromText(draft.fixed);
  return seconds ? { call_duration_seconds: seconds } : null;
}

function validRule(draft: Draft, modelId: string): ParsedRule | null {
  const rule = parsedRule(draft);
  if (!rule || modelId !== lumenStitch) return rule;
  const values = rule.supported_duration_seconds ?? [
    rule.min_duration_seconds ?? rule.call_duration_seconds,
    rule.max_duration_seconds ?? rule.call_duration_seconds,
  ];
  return values.every(n => Number.isInteger(n) && n >= 16 && n <= 30)
    && Number.isInteger(rule.step_duration_seconds ?? 1) ? rule : null;
}

function describe(rule: DurationRule & { call_duration_seconds: number | null }, copy: ReturnType<typeof getStrings>["adminVideoModels"]) {
  if (rule.duration_mode === "flexible") return `${rule.min_duration_seconds}–${rule.max_duration_seconds}s · ${copy.step} ${rule.step_duration_seconds}s`;
  if (rule.duration_mode === "supported_values") return rule.supported_duration_seconds?.map(copy.durationValue).join(" / ") ?? "";
  return rule.call_duration_seconds === null ? copy.durationUnconfigured : copy.durationValue(rule.call_duration_seconds);
}

export function VideoModelAdminPage() {
  const locale = detectLocale(typeof navigator === "undefined" ? null : navigator.language);
  const copy = getStrings(locale).adminVideoModels;
  const [catalog, setCatalog] = useState<AdminVideoModelCatalog | null>(null);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [savingModelId, setSavingModelId] = useState<string | null>(null);
  const [deletingModelId, setDeletingModelId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [confirmation, setConfirmation] = useState<PendingChange | null>(null);
  const [deleteConfirmation, setDeleteConfirmation] = useState<PendingDelete | null>(null);
  const [confirmationError, setConfirmationError] = useState<string | null>(null);
  const openerRef = useRef<HTMLButtonElement | null>(null);

  const loadCatalog = useCallback(async (mode: "initial" | "refresh" = "refresh") => {
    if (mode === "initial") setLoading(true);
    else setRefreshing(true);
    setError(null);
    setNotice(null);
    try {
      const response = await listAdminVideoModels();
      setCatalog(response);
      setDrafts(Object.fromEntries(response.models.map((item) => [
        item.model_id,
        initialDraft(item),
      ])));
      return response;
    } catch (caught) {
      if (caught instanceof AuthRequestError && caught.code === "forbidden") {
        setError(copy.forbidden);
      } else {
        setError(copy.loadError);
      }
      return null;
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, [copy.forbidden, copy.loadError]);

  useEffect(() => {
    void loadCatalog("initial");
  }, [loadCatalog]);

  const visibleModels = useMemo(() => {
    const normalized = query.trim().toLocaleLowerCase();
    if (!normalized) return catalog?.models ?? [];
    return (catalog?.models ?? []).filter((item) => (
      item.model_id.toLocaleLowerCase().includes(normalized)
    ));
  }, [catalog, query]);

  function requestSave(item: AdminVideoModelDurationItem, opener: HTMLButtonElement) {
    const draft = drafts[item.model_id];
    const rule = validRule(draft, item.model_id);
    if (!rule) {
      setError(copy.invalidDuration);
      return;
    }
    openerRef.current = opener;
    setError(null);
    setNotice(null);
    setConfirmationError(null);
    setConfirmation({ item, rule, draft, reason: "" });
  }

  async function confirmSave(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!confirmation || savingModelId || !confirmation.reason.trim()) return;
    const pending = confirmation;
    setSavingModelId(pending.item.model_id);
    setConfirmationError(null);
    try {
      const { item, rule, draft } = pending;
      const operations = { ...item.operation_rules };
      if (draft.scope !== "base") {
        operations[draft.scope] = {
          ...rule, verification_status: draft.verification,
          max_narrative_beats_per_unit: +draft.shots || null, max_reference_images: +draft.refs || null,
          supports_start_frame: draft.startFrame, supports_end_frame: draft.endFrame,
          supports_multi_shot_prompt: draft.multi,
        };
      }
      const saved = await updateAdminVideoModelDuration(pending.item.model_id, {
        ...(draft.scope === "base" ? rule : parsedRule(initialDraft(item)) ?? rule),
        ...(Object.keys(operations).length ? { operation_rules: operations } : {}),
        expected_version: pending.item.version ?? 0,
        reason: pending.reason.trim(),
      });
      setCatalog((current) => current ? {
        ...current,
        models: current.models.map((item) => item.model_id === saved.model_id
          ? { ...item, ...saved }
          : item),
      } : current);
      setDrafts((current) => ({
        ...current,
        [saved.model_id]: initialDraft({ ...item, ...saved }, draft.scope),
      }));
      setConfirmation(null);
      setNotice(copy.success(saved.model_id, saved.version ?? (pending.item.version ?? 0) + 1));
    } catch (caught) {
      if (caught instanceof AuthRequestError && caught.code === "conflict") {
        setConfirmation(null);
        await loadCatalog("refresh");
        setError(copy.conflict);
      } else if (caught instanceof AuthRequestError && caught.code === "csrf_invalid") {
        setConfirmationError(copy.csrfError);
      } else if (caught instanceof AuthRequestError && caught.code === "forbidden") {
        setConfirmationError(copy.forbidden);
      } else {
        setConfirmationError(copy.saveError);
      }
    } finally {
      setSavingModelId(null);
    }
  }

  function requestDelete(item: AdminVideoModelDurationItem, opener: HTMLButtonElement) {
    if (item.catalog_status !== "missing_from_catalog" || item.version === null) return;
    openerRef.current = opener;
    setError(null);
    setNotice(null);
    setConfirmationError(null);
    setDeleteConfirmation({ item, reason: "" });
  }

  async function confirmDelete(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!deleteConfirmation || deletingModelId || !deleteConfirmation.reason.trim()) return;
    const pending = deleteConfirmation;
    if (pending.item.version === null) return;
    setDeletingModelId(pending.item.model_id);
    setConfirmationError(null);
    try {
      await deleteAdminVideoModelDuration(pending.item.model_id, {
        expected_version: pending.item.version,
        reason: pending.reason.trim(),
      });
      setCatalog((current) => current ? {
        ...current,
        models: current.models.filter((item) => item.model_id !== pending.item.model_id),
      } : current);
      setDrafts((current) => {
        const next = { ...current };
        delete next[pending.item.model_id];
        return next;
      });
      setDeleteConfirmation(null);
      setNotice(copy.deleteSuccess(pending.item.model_id));
    } catch (caught) {
      if (caught instanceof AuthRequestError && caught.code === "conflict") {
        setDeleteConfirmation(null);
        await loadCatalog("refresh");
        setError(copy.deleteConflict);
      } else if (caught instanceof AuthRequestError && caught.code === "csrf_invalid") {
        setConfirmationError(copy.csrfError);
      } else if (caught instanceof AuthRequestError && caught.code === "forbidden") {
        setConfirmationError(copy.forbidden);
      } else if (caught instanceof AuthRequestError && caught.code === "server") {
        setConfirmationError(copy.deleteCatalogError);
      } else {
        setConfirmationError(copy.deleteError);
      }
    } finally {
      setDeletingModelId(null);
    }
  }

  return (
    <section className={`billing-admin-page billing-workspace ${styles.root}`} aria-labelledby="video-model-admin-title">
      <div className="page-heading billing-page-heading">
        <div>
          <span className="page-eyebrow">{copy.eyebrow}</span>
          <h1 id="video-model-admin-title">{copy.title}</h1>
          <p>{copy.description}</p>
        </div>
        <Button
          variant="secondary"
          icon={<RefreshCw size={16} />}
          loading={refreshing}
          disabled={loading || savingModelId !== null || deletingModelId !== null}
          onClick={() => void loadCatalog("refresh")}
        >
          {refreshing ? copy.refreshingAction : copy.refreshAction}
        </Button>
      </div>

      <ScriptCleanupPanel />

      {error ? <p className="billing-notice is-error" role="alert">{error}</p> : null}
      {notice ? (
        <p className="billing-notice is-success" role="status">
          <CheckCircle2 aria-hidden="true" size={15} /> {notice}
        </p>
      ) : null}
      {catalog?.catalog_refresh_status === "failed" ? (
        <p className={styles.catalogWarning} role="status">
          <AlertTriangle aria-hidden="true" size={16} />
          <span>{copy.catalogUnavailable}</span>
          {catalog.catalog_error_code ? <code>{catalog.catalog_error_code}</code> : null}
        </p>
      ) : null}

      {loading && !catalog ? (
        <p className="billing-loading" role="status">{copy.loading}</p>
      ) : catalog ? (
        <>
          <div className={styles.toolbar}>
            <label htmlFor="video-model-search">{copy.searchLabel}</label>
            <div className={styles.searchField}>
              <Search aria-hidden="true" size={16} />
              <input
                id="video-model-search"
                type="search"
                value={query}
                placeholder={copy.searchPlaceholder}
                onChange={(event) => setQuery(event.target.value)}
              />
            </div>
            <span role="status" aria-live="polite">
              {copy.resultCount(visibleModels.length, catalog.models.length)}
            </span>
          </div>

          {catalog.models.length === 0 ? (
            <p className="billing-empty">{copy.empty}</p>
          ) : visibleModels.length === 0 ? (
            <p className="billing-empty">{copy.noMatches}</p>
          ) : (
            <ul className={styles.modelList} aria-label={copy.modelListLabel}>
              {visibleModels.map((item) => {
                const draft = drafts[item.model_id] ?? initialDraft(item);
                const change = (patch: Partial<Draft>) => setDrafts((current) => ({
                  ...current, [item.model_id]: { ...draft, ...patch },
                }));
                const lumen = item.model_id === lumenStitch;
                const invalid = !validRule(draft, item.model_id);
                const unchanged = JSON.stringify(draft) === JSON.stringify(initialDraft(item, draft.scope));
                const saving = savingModelId === item.model_id;
                const deleting = deletingModelId === item.model_id;
                const validationId = `duration-error-${item.model_id.replace(/[^a-zA-Z0-9_-]/g, "-")}`;
                return (
                  <li key={item.model_id}>
                    <header className={styles.modelHeader}>
                      <span className={styles.modelIcon}><Video aria-hidden="true" size={17} /></span>
                      <code>{item.model_id}</code>
                      <span className={styles.badges}>
                        <span data-tone={item.configuration_status === "configured" ? "success" : "warning"}>
                          {item.configuration_status === "configured"
                            ? copy.configuredStatus
                            : copy.unconfiguredStatus}
                        </span>
                        <span data-tone={item.catalog_status === "available" ? "neutral" : "danger"}>
                          {item.catalog_status === "available"
                            ? copy.catalogAvailableStatus
                            : copy.catalogMissingStatus}
                        </span>
                      </span>
                    </header>

                    <dl className={styles.modelFacts}>
                      <div>
                        <dt>{copy.currentDurationLabel}</dt>
                        <dd>{describe(item, copy)}</dd>
                      </div>
                      <div>
                        <dt>{copy.versionLabel}</dt>
                        <dd>{item.version === null ? copy.newVersion : copy.versionValue(item.version)}</dd>
                      </div>
                      <div>
                        <dt>{copy.revisionLabel}</dt>
                        <dd><code>{item.profile_revision ?? copy.revisionUnavailable}</code></dd>
                      </div>
                      <div>
                        <dt>{copy.updatedLabel}</dt>
                        <dd>{formatUpdatedAt(item.updated_at, locale, copy.neverUpdated)}</dd>
                      </div>
                    </dl>

                    <div className={styles.editor}>
                      <fieldset className={styles.rules} disabled={saving}>
                        <label>{copy.scope}
                          <select aria-label={item.model_id + " · " + copy.scope} value={draft.scope}
                            onChange={(e) => change(initialDraft(item, e.target.value as Scope))}>
                            {scopes.map((key) => <option key={key} value={key}>{copy[key]}</option>)}
                          </select>
                        </label>
                        <label>{copy.mode}
                          <select aria-label={item.model_id + " · " + copy.mode} value={draft.mode}
                            onChange={(e) => change({ mode: e.target.value as DurationMode })}>
                            {(["fixed","flexible","supported_values"] as const).map((key) =>
                              <option key={key} value={key}>{copy[key]}</option>)}
                          </select>
                        </label>
                        {draft.scope !== "base" && <>
                          <label>{copy.verification}
                            <select value={draft.verification} onChange={(e) => change({ verification: e.target.value as Draft["verification"] })}>
                              {(["pending","verified","unsupported"] as const).map((key) =>
                                <option key={key} value={key}>{copy[key]}</option>)}
                            </select>
                          </label>
                          {(["shots","refs"] as const).map((key) => <label key={key}>{copy[key]}
                            <input type="number" min="1" placeholder={key === "shots" ? copy.unlimited : undefined} value={draft[key]} onChange={(e) => change({ [key]: e.target.value })}/>
                          </label>)}
                          {(["multi","startFrame","endFrame"] as const).map((key) => <label key={key}>
                            <input type="checkbox" checked={draft[key]} onChange={(e) => change({ [key]: e.target.checked })}/>{copy[key]}
                          </label>)}
                        </>}
                      </fieldset>
                      {draft.mode === "flexible" ? <fieldset className={styles.rules} disabled={saving}>
                        {(["minimum","maximum","step"] as const).map((key) => <label key={key}>{copy[key]}
                          <input type="number" min="0" step="any" value={draft[key]} onChange={(e) => change({ [key]: e.target.value })}/>
                        </label>)}
                      </fieldset> : draft.mode === "supported_values" ?
                        <label>{copy.values}<input className={styles.values} value={draft.values} disabled={saving}
                          placeholder="5, 10" onChange={(e) => change({ values: e.target.value })}/></label> :
                      <label htmlFor={`duration-${validationId}`}>
                        {copy.durationInputLabel(item.model_id)}
                        <span className={styles.durationInput}>
                          <Clock3 aria-hidden="true" size={15} />
                          <input
                            id={`duration-${validationId}`}
                            type="number"
                            min={lumen ? 16 : 0}
                            max={lumen ? 30 : undefined}
                            step={lumen ? 1 : "any"}
                            inputMode="decimal"
                            value={draft.fixed}
                            disabled={saving}
                            aria-label={copy.durationInputLabel(item.model_id)}
                            aria-invalid={invalid}
                            aria-describedby={invalid ? validationId : undefined}
                            onChange={(event) => change({ fixed: event.target.value })}
                          />
                          <span aria-hidden="true">s</span>
                        </span>
                      </label>}
                      {lumen ? <small id={validationId} className={invalid ? styles.validation : undefined}>
                        {locale === "en" ? "720p · Fixed by provider. Set 16–30 whole seconds per unit." : "720p · 渠道固定。每个视频单元可设 16–30 秒，请填写整数。"}
                      </small> : invalid ? <small id={validationId} className={styles.validation}>{draft.mode === "fixed" ? copy.invalidDuration : copy.invalidRule}</small> : null}
                      <Button
                        variant="primary"
                        icon={<Save size={15} />}
                        loading={saving}
                        disabled={invalid || unchanged || savingModelId !== null}
                        onClick={(event) => requestSave(item, event.currentTarget)}
                      >
                        {saving ? copy.savingAction : copy.saveAction}
                      </Button>
                      {catalog.catalog_refresh_status === "ok"
                        && item.catalog_status === "missing_from_catalog"
                        && item.version !== null ? (
                        <Button
                          className={styles.deleteButton}
                          variant="danger"
                          icon={<Trash2 size={15} />}
                          loading={deleting}
                          disabled={savingModelId !== null || deletingModelId !== null}
                          onClick={(event) => requestDelete(item, event.currentTarget)}
                        >
                          {deleting ? copy.deletingAction : copy.deleteAction}
                        </Button>
                      ) : null}
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </>
      ) : (
        <div className={styles.loadFailure}>
          <p>{copy.loadError}</p>
          <Button variant="secondary" icon={<RefreshCw size={15} />} onClick={() => void loadCatalog("initial")}>
            {copy.retryAction}
          </Button>
        </div>
      )}

      <Dialog
        open={confirmation !== null}
        closeDisabled={savingModelId !== null}
        openerRef={openerRef}
        title={confirmation ? copy.confirmTitle(confirmation.item.model_id) : ""}
        onClose={() => {
          if (!savingModelId) setConfirmation(null);
        }}
      >
        {confirmation ? (
          <form className={styles.confirmation} onSubmit={(event) => void confirmSave(event)}>
            <p>{copy.confirmDescription(
              describe(confirmation.draft.scope === "base" ? confirmation.item :
                confirmation.item.operation_rules?.[confirmation.draft.scope] ?? confirmation.item, copy),
              describe(confirmation.rule, copy),
            )}</p>
            {confirmation.draft.scope !== "base" && <p>
              {copy[confirmation.draft.scope]} · {copy[confirmation.draft.verification]} · {copy.shots} {confirmation.draft.shots || copy.unlimited}
              {confirmation.draft.refs && ` · ${copy.refs} ${confirmation.draft.refs}`}
              {(["multi","startFrame","endFrame"] as const).filter((key) => confirmation.draft[key]).map((key) => ` · ${copy[key]}`)}
            </p>}
            <label htmlFor="video-model-change-reason">
              {copy.reasonLabel}
              <textarea
                id="video-model-change-reason"
                autoFocus
                maxLength={500}
                rows={4}
                value={confirmation.reason}
                disabled={savingModelId !== null}
                placeholder={copy.reasonPlaceholder}
                onChange={(event) => setConfirmation((current) => current
                  ? { ...current, reason: event.target.value }
                  : current)}
              />
            </label>
            <p className={styles.auditNotice}>{copy.auditNotice}</p>
            {confirmationError ? <p className={styles.dialogError} role="alert">{confirmationError}</p> : null}
            <footer>
              <Button variant="secondary" disabled={savingModelId !== null} onClick={() => setConfirmation(null)}>
                {copy.cancelAction}
              </Button>
              <Button
                type="submit"
                variant="primary"
                icon={<Save size={15} />}
                loading={savingModelId !== null}
                disabled={!confirmation.reason.trim()}
              >
                {savingModelId ? copy.savingAction : copy.confirmAction}
              </Button>
            </footer>
          </form>
        ) : null}
      </Dialog>

      <Dialog
        open={deleteConfirmation !== null}
        closeDisabled={deletingModelId !== null}
        openerRef={openerRef}
        title={deleteConfirmation ? copy.deleteTitle(deleteConfirmation.item.model_id) : ""}
        onClose={() => {
          if (!deletingModelId) setDeleteConfirmation(null);
        }}
      >
        {deleteConfirmation ? (
          <form className={styles.confirmation} onSubmit={(event) => void confirmDelete(event)}>
            <p>{copy.deleteDescription(deleteConfirmation.item.model_id)}</p>
            <label htmlFor="video-model-delete-reason">
              {copy.deleteReasonLabel}
              <textarea
                id="video-model-delete-reason"
                autoFocus
                maxLength={500}
                rows={4}
                value={deleteConfirmation.reason}
                disabled={deletingModelId !== null}
                placeholder={copy.deleteReasonPlaceholder}
                onChange={(event) => setDeleteConfirmation((current) => current
                  ? { ...current, reason: event.target.value }
                  : current)}
              />
            </label>
            <p className={styles.auditNotice}>{copy.auditNotice}</p>
            {confirmationError ? <p className={styles.dialogError} role="alert">{confirmationError}</p> : null}
            <footer>
              <Button variant="secondary" disabled={deletingModelId !== null} onClick={() => setDeleteConfirmation(null)}>
                {copy.cancelAction}
              </Button>
              <Button
                type="submit"
                variant="danger"
                icon={<Trash2 size={15} />}
                loading={deletingModelId !== null}
                disabled={!deleteConfirmation.reason.trim()}
              >
                {deletingModelId ? copy.deletingAction : copy.confirmDeleteAction}
              </Button>
            </footer>
          </form>
        ) : null}
      </Dialog>
    </section>
  );
}

function formatUpdatedAt(value: string | null, locale: "en" | "zh", fallback: string): string {
  if (!value) return fallback;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return fallback;
  return new Intl.DateTimeFormat(locale === "zh" ? "zh-CN" : "en", {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(date);
}
