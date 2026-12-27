import {
  ArrowLeft, ChevronDown, FolderOpen, Plus, Sparkles,
  Search,
  Upload,
  X,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState, type ChangeEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { projectRoutes } from "../app/routes";
import { batches, waitingToContinue, type Run, type RunSummary } from "../features/episodes/episodeBatch";
import { ModelDefaults, ProjectCollection } from "../features/episodes/ProjectTools";
import { EpisodeTemplates } from "../features/episodes/EpisodeTemplates";
import { ScriptProjectRow } from "../features/episodes/ProjectTree";
import { RunDashboard } from "../features/episodes/RunDashboard";
import { ProjectComposer } from "../components/projects/ProjectComposer";
import { ProjectCard } from "../components/projects/ProjectCard";
import type { DraftProjectRequest, ShortDramaProjectResponse } from "../domain/types";
import { projectRepository } from "../features/projects/ProjectRepository";
import { getStrings } from "../i18n";
import { ProjectImportConflictError } from "../localdb/exportProject";
import { BackupWorkerUnavailableError } from "../localdb/backupArchiveClient";
import type { BackupReadProgress } from "../localdb/backupFormat";
import type { LocalProjectSummary } from "../localdb/types";
import { downloadBlob } from "../utils/downloadBlob";
import { Button, Dialog } from "../shared/ui";
import styles from "./ProjectsPage.module.css";
import utility from "./ProjectUtilities.module.css";

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback;
}

function isAbortError(error: unknown): boolean {
  if (!error || typeof error !== "object") return false;
  return "name" in error && (error as { name?: unknown }).name === "AbortError";
}

type ImportSource =
  | { kind: "archive"; file: File }
  | { kind: "directory"; files: File[] };

const directoryPickerAttributes = { webkitdirectory: "" } as const;

export interface ProjectsPageProps {
  onCreateDraft?: (input: DraftProjectRequest) => Promise<ShortDramaProjectResponse>;
  onStarted?: (projectId: string, initialMessage: string, textModel: string) => void;
  onSessionExpired?: () => void;
  walletAvailableUnits?: number | null;
  autoFocusComposer?: boolean;
}

export function ProjectsPage({
  autoFocusComposer = false,
  onCreateDraft = (input) => projectRepository.createDraft(input),
  onSessionExpired,
  onStarted,
  walletAvailableUnits = null,
}: ProjectsPageProps = {}) {
  const strings = getStrings("zh").projectsPage;
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const section = params.get("section");
  const assets = section === "assets";
  const films = section === "films";
  const canvas = section === "canvas";
  const collection = films || canvas;
  const mode = params.get("create") ?? (autoFocusComposer && !section ? "idea" : null);
  const creating = mode === "script" || mode === "idea";
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [runsError, setRunsError] = useState(false);
  const [loadingRuns, setLoadingRuns] = useState(true);
  const [filter, setFilter] = useState("all");
  useEffect(() => { setFilter("all"); setSearchQuery(""); setCreated(""); }, [section]);
  const [retry, setRetry] = useState(0);
  const [created, setCreated] = useState("");
  const [projects, setProjects] = useState<LocalProjectSummary[]>([]);
  const [searchQuery, setSearchQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<LocalProjectSummary | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [exportingIds, setExportingIds] = useState<Set<string>>(() => new Set());
  const [importing, setImporting] = useState(false);
  const [importProgress, setImportProgress] = useState<BackupReadProgress | null>(null);
  const [workerUnavailable, setWorkerUnavailable] = useState(false);
  const [importConflict, setImportConflict] = useState<{
    source: ImportSource;
    projectId: string;
  } | null>(null);
  const deleteOpenerRef = useRef<HTMLButtonElement | null>(null);
  const exportingIdsRef = useRef(new Set<string>());
  const importControllerRef = useRef<AbortController | null>(null);

  const onProgress = useCallback((data: Run) => {
    setRuns(current => current.map(item => item.id === data.id ? {
      ...item, status: data.status, review_approved: waitingToContinue(data), episode_count: data.episodes.length,
      selected_count: data.episodes.filter(e => e.stage !== "draft").length,
      completed_count: data.episodes.filter(e => e.stage === "complete").length,
      project_ids: data.episodes.flatMap(e => e.project_id ? [e.project_id] : []),
    } : item));
  }, []);

  useEffect(() => {
    if (creating) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const {runs: list} = await batches.list();
        if (!active) return;
        if (!Array.isArray(list)) throw new Error();
        setRuns(list);
        setRunsError(false);
        if (list.some(item => item.status === "running")) timer = setTimeout(refresh, 8000);
      } catch {
        if (active) setRunsError(true);
      } finally {
        if (active) setLoadingRuns(false);
      }
    }
    void refresh();
    return () => { active = false; clearTimeout(timer); };
  }, [creating, retry]);

  useEffect(() => {
    if (creating) return;
    let active = true;
    setLoading(true);
    projectRepository.list()
      .then((summaries) => {
        if (active) setProjects(summaries);
      })
      .catch((loadError: unknown) => {
        if (active) setError(errorMessage(loadError, strings.loadError));
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
      importControllerRef.current?.abort();
    };
  }, [strings.loadError, creating]);

  async function handleDelete() {
    if (!deleteTarget) return;
    setDeleting(true);
    setError(null);

    try {
      await projectRepository.delete(deleteTarget.id);
      setProjects((current) => current.filter((project) => project.id !== deleteTarget.id));
      setDeleteTarget(null);
    } catch (deleteError) {
      setError(errorMessage(deleteError, strings.deleteError));
    } finally {
      setDeleting(false);
    }
  }

  function openDeleteDialog(project: LocalProjectSummary, opener: HTMLButtonElement) {
    deleteOpenerRef.current = opener;
    setDeleteTarget(project);
  }

  function closeDeleteDialog() {
    if (deleting) {
      return;
    }
    setDeleteTarget(null);
    window.queueMicrotask(() => deleteOpenerRef.current?.focus());
  }

  async function handleExport(project: LocalProjectSummary) {
    if (exportingIdsRef.current.has(project.id)) return;
    exportingIdsRef.current.add(project.id);
    setExportingIds(new Set(exportingIdsRef.current));
    setError(null);

    try {
      const blob = await projectRepository.exportBackup(project.id);
      downloadBlob(blob, `${project.title}.omproj`);
    } catch (exportError) {
      setError(errorMessage(exportError, strings.exportError));
    } finally {
      exportingIdsRef.current.delete(project.id);
      setExportingIds(new Set(exportingIdsRef.current));
    }
  }

  async function runImport(source: ImportSource, overwrite = false) {
    const controller = new AbortController();
    importControllerRef.current = controller;
    setImporting(true);
    setImportProgress(null);
    setError(null);
    try {
      const options = {
        ...(overwrite ? { overwrite: true } : {}),
        signal: controller.signal,
        onProgress: (progress: BackupReadProgress) => { setImportProgress(progress); },
      };
      const snapshot = source.kind === "archive"
        ? await projectRepository.importBackup(source.file, options)
        : await projectRepository.importBackupDirectory(source.files, options);
      navigate(projectRoutes.storyboard(snapshot.project.id));
    } catch (importError) {
      if (importError instanceof ProjectImportConflictError && !overwrite) {
        setImportConflict({ source, projectId: importError.projectId });
      } else if (isAbortError(importError)) {
        // Cancellation is an expected user action.
      } else if (
        source.kind === "archive" &&
        importError instanceof BackupWorkerUnavailableError
      ) {
        setWorkerUnavailable(true);
        setError(strings.workerUnavailableError);
      } else {
        setError(errorMessage(importError, strings.importError));
      }
    } finally {
      if (importControllerRef.current === controller) {
        importControllerRef.current = null;
        setImporting(false);
        setImportProgress(null);
      }
    }
  }

  async function handleArchiveImport(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file) return;
    event.target.value = "";
    await runImport({ kind: "archive", file });
  }

  async function handleDirectoryImport(event: ChangeEvent<HTMLInputElement>) {
    const files = Array.from(event.target.files ?? []);
    if (files.length === 0) return;
    event.target.value = "";
    await runImport({ kind: "directory", files });
  }

  async function confirmOverwrite() {
    if (!importConflict) return;
    const { source } = importConflict;
    setImportConflict(null);
    await runImport(source, true);
  }

  const normalizedQuery = searchQuery.trim().toLocaleLowerCase("zh-CN");
  const childIds = new Set(runs.flatMap(r => r.project_ids ?? []));
  const legacy = projects.filter(item => !childIds.has(item.id));
  const matches = (title: string) => title.toLocaleLowerCase("zh-CN").includes(normalizedQuery);
  const visibleProjects = legacy.filter(item => !canvas && (!films || item.hasFinalRender) && matches(item.title) &&
    (filter === "all" || (filter === "complete" && item.hasFinalRender)));
  const projectStatus = (r: RunSummary) =>
    r.status === "complete" && (r.completed_count ?? 0) < (r.episode_count ?? 0) ? "partial" : r.status;
  const pending = (r: RunSummary) => ["draft","attention","requests","review","paused","partial"].includes(projectStatus(r));
  const visibleRuns = runs.filter(r => (!films || (r.completed_count ?? 0) > 0) && matches(r.title) &&
    (filter === "all" || (filter === "pending" ? pending(r) : projectStatus(r) === filter)));
  const totals = [
    ["all", "全部", runs.length + legacy.length],
    ["running", "制作中", runs.filter(r => r.status === "running").length],
    ["pending", "待处理", runs.filter(pending).length],
    ["complete", "已完成", runs.filter(r => projectStatus(r) === "complete").length + legacy.filter(p => p.hasFinalRender).length],
  ] as const;
  function closeComposer() {
    setParams({}, {replace: true, state: null});
  }
  const startProject = onStarted ?? ((projectId: string, initialMessage: string, textModel: string) => {
    navigate(projectRoutes.idea(projectId), { state: { initialMessage, textModel } });
  });

  if (section === "models") return <ModelDefaults />;
  if (section === "templates") return (
    <section className={styles.creation}>
      <div className={styles.titleBar}><h1>提示词库</h1></div>
      <EpisodeTemplates expanded />
    </section>
  );

  if (creating) return (
    <section className={styles.creation}>
      <div className={styles.titleBar}>
        <Button icon={<ArrowLeft size={16} />} variant="ghost" onClick={closeComposer}>我的项目</Button>
        <h1>新建项目</h1>
      </div>
      <ProjectComposer
          startWithScript={mode === "script"}
          onCreated={() => {
            setCreated("项目已创建，可展开查看各集进度。");
            setSearchQuery(""); setFilter("all"); setLoadingRuns(true); closeComposer();
          }}
          autoFocus={autoFocusComposer}
          onCreateDraft={onCreateDraft}
          onStarted={startProject}
          onSessionExpired={onSessionExpired}
          walletAvailableUnits={walletAvailableUnits}
        />
    </section>
  );

  return (
    <section key={section} className={`projects-page ${styles.home}`} aria-labelledby="projects-title">
      <div className={styles.titleBar}>
        <h1 id="projects-title">{assets ? "项目资源" : films ? "成片库" : canvas ? "无限画布" : "我的项目"}</h1>
        {!assets && !collection && <div className={styles.newActions}>
          <Button icon={<Sparkles size={15} />} onClick={() => setParams({create:"idea"})}>灵感创作</Button>
          <Button variant="primary" icon={<Plus size={16} />} onClick={() => setParams({create:"script"})}>一键成片</Button>
        </div>}
      </div>
      {created && <div className={styles.notice} role="status">{created}
        <button type="button" aria-label="关闭提示" onClick={() => setCreated("")}><X size={14} /></button>
      </div>}
      <section className={styles.library} aria-label="项目列表">
        <header className={styles.tools}>
          {!collection && <div className={styles.filters} role="group" aria-label="项目状态">
            {totals.map(([value, name, count]) => <button key={value} type="button"
              aria-pressed={filter === value} onClick={() => setFilter(value)}>{name} <span>{count}</span></button>)}
          </div>}
          <div className={utility.utilities}>
            <label className="project-search">
              <Search aria-hidden="true" size={15} />
              <span className="sr-only">搜索项目</span>
              <input
                type="search"
                value={searchQuery}
                placeholder="搜索项目"
                onChange={(event) => setSearchQuery(event.target.value)}
              />
            </label>
            {!collection && <details className={utility.backup}>
              <summary>导入备份 <ChevronDown size={13} /></summary>
              <div>
            <label className={`button-like ${workerUnavailable ? "secondary-import-action" : ""}`}>
              <Upload aria-hidden="true" size={15} />
              {importing ? strings.importingAction : strings.importAction}
              <input
                className="sr-only"
                type="file"
                accept=".omproj,.zip"
                aria-label={strings.importAction}
                disabled={importing}
                onChange={handleArchiveImport}
              />
            </label>
            <label className={`button-like ${workerUnavailable ? "primary-import-action" : ""}`}>
              <FolderOpen aria-hidden="true" size={15} />
              {strings.importDirectoryAction}
              <input
                {...directoryPickerAttributes}
                className="sr-only"
                type="file"
                multiple
                aria-label={strings.importDirectoryAction}
                disabled={importing}
                onChange={handleDirectoryImport}
              />
            </label>
            </div>
            </details>}
            {importing ? (
              <button
                className="cancel-import-action"
                type="button"
                onClick={() => importControllerRef.current?.abort()}
              >
                <X aria-hidden="true" size={15} />
                {strings.cancelImportAction}
              </button>
            ) : null}
          </div>
        </header>

        {error ? <p role="alert">{error}</p> : null}
        {importProgress ? (
          <p className="import-progress" role="status" aria-live="polite">
            {strings.importProgress(
              importProgress.bytesRead,
              importProgress.totalBytes,
              importProgress.entriesRead,
              importProgress.totalEntries,
            )}
          </p>
        ) : null}
        {runsError && <div aria-live="polite" className={styles.notice}>暂时无法读取剧本项目。
          <Button onClick={() => setRetry(v => v + 1)}>重新加载</Button></div>}
        {(loading || loadingRuns) && <p role="status">{strings.loading}</p>}
        {!loading && !loadingRuns && !visibleRuns.length && !visibleProjects.length &&
          <div className={styles.empty}>{normalizedQuery || filter !== "all" ? "没有匹配的项目。" : films ? "完成制作后，成片会出现在这里。" : "点击「一键成片」，导入第一份剧本。"}</div>}
        {visibleRuns.length > 0 && (
          <div className={styles.tableFrame}>
            <div className={styles.tableHeader} data-actions={!assets && !collection} aria-hidden="true">
              <span className={styles.colTitle}>项目</span>
              <span className={styles.colProgress}>进度</span>
              <span className={styles.colStatus}>状态</span>
              <span className={styles.colUpdated}>最近编辑</span>
              {!assets && !collection && <span className={styles.colAction}>操作</span>}
            </div>
            <div key={section} className={styles.scripts}>
              {visibleRuns.map(item => (
                <ScriptProjectRow key={item.id} actions={!assets && !collection} title={item.title} status={projectStatus(item)} reviewApproved={item.review_approved}
                  episodeCount={item.episode_count ?? 1} selectedCount={item.selected_count ?? item.project_ids?.length} completedCount={item.completed_count ?? 0}
                  updatedAt={formatUpdatedAt(item.updated_at ?? item.created_at)}>
                  {collection ? <ProjectCollection id={item.id} films={films}/> :
                    (quick: boolean) => <RunDashboard id={item.id} onProgress={onProgress} assetsOnly={assets} quick={quick ? projectStatus(item) : undefined} />}
                </ScriptProjectRow>
              ))}
            </div>
          </div>
        )}
        {!loading && !loadingRuns && visibleProjects.length > 0 ? (
          <div className={`project-history ${styles.legacySection}`}>
          <h2 className={styles.legacyTitle}>独立作品</h2>
          <ul className={assets ? utility.assetList : styles.projectGrid}>
            {visibleProjects.map((project) => assets || films ?
              <li key={project.id} className={utility.assetItem}>
                <Link className={utility.assetLink} to={films ? projectRoutes.production(project.id) : projectRoutes.resources(project.id)}>
                  <FolderOpen size={15} strokeWidth={1.75} aria-hidden="true" />
                  <span>{project.title}</span>
                  <span className={utility.assetMeta}>{films ? "查看成片" : "资源库"}</span>
                </Link>
              </li> : (
              <ProjectCard
                key={project.id}
                project={project}
                exporting={exportingIds.has(project.id)}
                onExport={(item) => void handleExport(item)}
                onDelete={openDeleteDialog}
              />
            ))}
          </ul>
          </div>
        ) : null}
      </section>

      <Dialog
        open={Boolean(deleteTarget)}
        title={strings.deleteDialogTitle}
        openerRef={deleteOpenerRef}
        onClose={closeDeleteDialog}
      >
        {deleteTarget ? (
          <>
          <p>{strings.deleteDialogBody(deleteTarget.title)}</p>
          <div>
            <Button type="button" disabled={deleting} onClick={closeDeleteDialog}>
              {strings.cancelAction}
            </Button>
            <Button className="async-action" variant="danger" loading={deleting} type="button" onClick={() => void handleDelete()}>
              {deleting ? strings.deletingAction : strings.confirmDeleteAction}
            </Button>
          </div>
          </>
        ) : null}
      </Dialog>

      <Dialog
        open={Boolean(importConflict)}
        title={strings.overwriteDialogTitle}
        onClose={() => { if (!importing) setImportConflict(null); }}
      >
        {importConflict ? (
          <>
          <p>
            {strings.overwriteDialogBody(
              projects.find((project) => project.id === importConflict.projectId)?.title ??
                importConflict.projectId,
            )}
          </p>
          <div>
            <Button
              type="button"
              disabled={importing}
              onClick={() => setImportConflict(null)}
            >
              {strings.cancelAction}
            </Button>
            <Button
              variant="danger"
              type="button"
              loading={importing}
              onClick={() => void confirmOverwrite()}
            >
              {importing ? strings.overwritingAction : strings.confirmOverwriteAction}
            </Button>
          </div>
          </>
        ) : null}
      </Dialog>
    </section>
  );
}

function formatUpdatedAt(date: string) {
  const parsed = new Date(/(?:Z|[+-]\d{2}:\d{2})$/i.test(date) ? date : date + "Z");
  return Number.isNaN(parsed.valueOf()) ? "" : parsed.toLocaleString("zh-CN", {
    month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit",
  });
}
