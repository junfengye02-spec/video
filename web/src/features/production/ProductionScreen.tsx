import { ChevronRight, Film, RefreshCw, SlidersHorizontal, WalletCards } from "lucide-react";
import { Link } from "react-router-dom";
import { Dialog } from "../../shared/ui/Dialog";
import { ConsistencyPanel } from "../../components/ConsistencyPanel";
import { CommandErrorNotice } from "../../components/feedback/DomainErrorBoundary";
import { JobProgress } from "../../components/JobProgress";
import { FinalRenderPanel } from "../../components/production/FinalRenderPanel";
import { ShotSelectionPanel } from "../../components/production/ShotSelectionPanel";
import { WorkflowArtifacts } from "../../components/production/WorkflowArtifacts";
import type { ProductionRenderScope, RenderPreparation } from "../../domain/types";
import { useEffect, useMemo, useState } from "react";
import styles from "./ProductionScreen.module.css";
import { useProductionController, type ProductionControllerProps } from "./model/useProductionController";
import { formatCnyUnits } from "../../billing/money";

function units(value: number): string {
  return formatCnyUnits(value);
}

function ConfirmationContent({
  preparation,
  remaking,
  submitting,
  strings,
  onCancel,
  onConfirm,
}: {
  preparation: RenderPreparation;
  remaking: boolean;
  submitting: boolean;
  strings: ReturnType<typeof import("../../i18n").getStrings>["production"]["confirmation"];
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const insufficient = preparation.estimated_units !== null && preparation.estimated_units > preparation.available_units;
  const notReady = preparation.readiness?.ready === false;
  return (
    <>
      {remaking ? <p className={styles.remakeNotice}>{strings.remakeNotice}</p> : null}
      <dl className="production-confirm-stats">
        <div><dt>{strings.generateLabel}</dt><dd>{preparation.shot_summary.to_generate}</dd></div>
        <div><dt>{strings.reuseLabel}</dt><dd>{preparation.shot_summary.reusable}</dd></div>
        <div><dt>{strings.estimateLabel}</dt><dd>{preparation.estimated_units == null ? "暂无可靠报价" : units(preparation.estimated_units)}</dd></div>
        <div><dt>{strings.balanceLabel}</dt><dd>{units(preparation.available_units)}</dd></div>
      </dl>
      <div className="production-confirm-detail">
        {preparation.render_scope?.kind === "episode" && preparation.render_scope.episode_number !== null ? (
          <p>
            <strong>{strings.scopeLabel}</strong>
            <span>{strings.episodeScope(
              preparation.render_scope.episode_number,
              preparation.render_scope.episode_title ?? "",
            )}</span>
          </p>
        ) : null}
        <p><strong>{strings.outputLabel}</strong><span>{preparation.output.resolution} · {preparation.output.aspect_ratio} · {preparation.output.format.toUpperCase()} · {preparation.output.target_duration_seconds != null
          ? strings.durationComparison(preparation.output.duration_seconds, preparation.output.target_duration_seconds)
          : `${preparation.output.duration_seconds}s`}</span></p>
        <p><strong>{strings.continuityLabel}</strong><span>{preparation.continuity.characters} {strings.charactersUnit} · {preparation.continuity.locations} {strings.locationsUnit} · {preparation.continuity.props} {strings.propsUnit} · {preparation.continuity.bound_assets} {strings.bindingsUnit}</span></p>
      </div>
      {insufficient ? <div className="production-quota-warning" role="alert"><WalletCards aria-hidden="true" size={18} /><p><strong>{strings.insufficientTitle}</strong><span>{strings.insufficientBody}</span></p><Link to="/wallet">{strings.walletAction}</Link></div> : null}
      {notReady ? (
        <ul className="production-readiness-list" aria-label={strings.title}>
          {preparation.readiness?.blockers.map((blocker, index) => (
            <li key={`${blocker.code}:${blocker.shot_id ?? index}`}>{blocker.message}</li>
          ))}
        </ul>
      ) : null}
      <footer>
        <button className="secondary-button" disabled={submitting} onClick={onCancel} type="button">{strings.cancelAction}</button>
        <button className="primary-button async-action" disabled={submitting || insufficient || notReady} onClick={onConfirm} type="button"><Film aria-hidden="true" size={16} />{submitting ? strings.submittingAction : remaking ? strings.remakeConfirmAction : strings.confirmAction}</button>
      </footer>
    </>
  );
}

export function ProductionScreen(props: ProductionControllerProps) {
  // Never carry a prepared confirmation across projects or episode changes.
  const scope = props.production?.render_scope?.episode_number ?? props.continuityPlan?.active_episode_number;
  const key = JSON.stringify([props.projectId, scope, props.shots.map(s => [s.id, s.version, s.episode_number])]);
  return <ProductionWorkspace key={key} {...props} />;
}

function ProductionWorkspace(props: ProductionControllerProps) {
  const controller = useProductionController(props);
  const {
    strings, commandError, confirmation, preparing, submitting, triggerRef, activeJob,
    serverRendering, renderDisabled, remaking, closeConfirmation, handleRender, handlePrepare,
  } = controller;
  const output = props.production?.output ?? null;
  const continuityPlan = props.continuityPlan ?? null;
  const renderScope: ProductionRenderScope = props.production?.render_scope ?? (
    continuityPlan
      && (continuityPlan.project_type !== "single_video" || continuityPlan.episodes.length > 0)
      ? {
          kind: "episode",
          episode_number: continuityPlan.active_episode_number ?? 1,
          episode_title: continuityPlan.episodes.find(
            (episode) => episode.episode_number === (continuityPlan.active_episode_number ?? 1),
          )?.title ?? null,
          total_episodes: continuityPlan.episodes.length,
        }
      : { kind: "single_video", episode_number: null, episode_title: null, total_episodes: 0 }
  );
  const hasEpisodeTags = props.shots.some((shot) => shot.episode_number !== null && shot.episode_number !== undefined);
  const scopedShots = useMemo(() => (
    renderScope.kind === "episode" && renderScope.episode_number !== null && hasEpisodeTags
      ? props.shots.filter((shot) => shot.episode_number === renderScope.episode_number)
      : props.shots
  ), [hasEpisodeTags, props.shots, renderScope.episode_number, renderScope.kind]);
  const scopedShotKey = scopedShots.map((shot) => shot.id).join("|");
  const [selectedShotIds, setSelectedShotIds] = useState<string[]>(() => scopedShots.map((shot) => shot.id));
  const [retryingItemId, setRetryingItemId] = useState<string | null>(null);
  const [rangeOpen, setRangeOpen] = useState(false);

  useEffect(() => {
    setSelectedShotIds(scopedShots.map((shot) => shot.id));
  }, [props.projectId, renderScope.episode_number, renderScope.kind, scopedShotKey]);

  const toggleShot = (shotId: string) => {
    setSelectedShotIds((current) => (
      current.includes(shotId)
        ? current.filter((id) => id !== shotId)
        : scopedShots.filter((shot) => current.includes(shot.id) || shot.id === shotId).map((shot) => shot.id)
    ));
  };

  const readiness = props.production?.readiness ?? null;
  const [playableUrl, setPlayableUrl] = useState<string | null>(null);
  const hasFinalVideo = Boolean(props.finalPath || (props.finalRenderUrl && props.finalRenderUrl === playableUrl));
  const awaitingPayment = activeJob?.status === "awaiting_payment";
  const isRunning = !awaitingPayment && (props.rendering || serverRendering);
  const isFailed = awaitingPayment || activeJob?.status === "failed" || activeJob?.status === "partial_failure";
  const blockers = readiness?.blockers.filter(b => !b.shot_id || selectedShotIds.includes(b.shot_id)) ?? [];
  const isBlocked = readiness?.ready === false && (!readiness.blockers.length || blockers.length > 0);
  const selectionEmpty = selectedShotIds.length === 0;
  const renderCommandDisabled = renderDisabled || selectionEmpty || isBlocked || retryingItemId !== null
    || Boolean(confirmation || (isFailed && activeJob?.retryable));

  const statusTone = isRunning
    ? "running"
    : isFailed
      ? "failed"
      : hasFinalVideo
        ? "delivered"
        : isBlocked
          ? "blocked"
          : props.shotCount
            ? readiness?.ready
              ? "ready"
              : "pending"
            : "empty";

  const statusLabel = awaitingPayment ? "等待支付" : isRunning
    ? strings.statusLabels.running
    : isFailed
      ? strings.statusLabels.failed
      : hasFinalVideo
        ? "成片已生成 · 可交付"
        : isBlocked
          ? "存在阻断问题"
          : props.shotCount
            ? readiness?.ready
              ? "素材已齐，可以合成"
              : "待合成"
            : strings.statusLabels.empty;

  const episodeRenderAction = renderScope.kind === "episode" && renderScope.episode_number !== null
    ? (remaking
      ? strings.remakeEpisodeAction(renderScope.episode_number)
      : strings.renderEpisodeAction(renderScope.episode_number))
    : null;

  const primaryRenderText = isRunning || submitting
    ? strings.renderingAction
    : preparing
      ? strings.preparingAction
      : episodeRenderAction ?? (remaking ? strings.remakeAction : strings.renderAction);

  const retryTask = async (taskId: string, itemId: string) => {
    if (!props.onRetryTaskItem || retryingItemId) return;
    setRetryingItemId(itemId);
    try {
      await controller.recover(async () => {
        await props.onRetryTaskItem?.(taskId, itemId);
        await props.onRefresh?.();
      });
    } finally {
      setRetryingItemId(null);
    }
  };

  const consistencyIssueCount = props.consistencyReport?.issues.length ?? 0;
  const showActiveProgress = isRunning || isFailed || props.connectionState === "disconnected";
  const blockerCount = blockers.length;
  const renderButton = (
    <button
      className={`${hasFinalVideo ? "secondary-button" : "render-button primary-button"} async-action`}
      disabled={renderCommandDisabled}
      onClick={() => { void handlePrepare(selectedShotIds); }}
      ref={triggerRef}
      type="button"
    >
      <Film aria-hidden="true" size={16} />
      {primaryRenderText}
    </button>
  );
  const refreshAction = props.onRefresh;
  const refresh = refreshAction ? () => controller.recover(refreshAction) : undefined;

  return (
    <section className={`${styles.root} production-page`} aria-label={strings.pageLabel}>
      <header className={`${styles.header} production-page-heading`}>
        <div>
          <span>{strings.eyebrow}</span>
          <h1>{strings.title}</h1>
          <p>{strings.description}</p>
        </div>
        <strong className={styles.statusBadge} data-status={statusTone}>{statusLabel}</strong>
      </header>

      <div className={`${styles.layout} production-layout`}>
        <main className={`${styles.main} production-main`}>
          <FinalRenderPanel
            activeEpisodeNumber={renderScope.episode_number}
            aspectRatio={output?.aspect_ratio ?? null}
            downloading={props.downloading}
            episodeOutputs={props.renderReport?.outputs ?? []}
            episodePlan={continuityPlan?.episodes ?? []}
            finalPath={props.finalPath}
            finalRenderUrl={props.finalRenderUrl}
            projectId={props.projectId}
            onPlayableChange={setPlayableUrl}
            strings={strings.finalRender}
            onDownload={props.onDownload}
          />

          {!hasFinalVideo ? (
            <section className={styles.nextStepCard} aria-label="下一步" data-state={statusTone}>
              <div className={styles.nextStepCopy}>
                <span className={styles.nextStepEyebrow}>下一步</span>
                <h2>
                  {isRunning
                    ? "正在合成成片"
                    : awaitingPayment ? "请核对余额后重试原任务"
                    : isFailed
                      ? "合成未完成，请先处理失败项"
                      : isBlocked
                        ? `有 ${blockerCount} 个阻断问题需要处理`
                        : props.shotCount
                          ? readiness?.ready
                            ? "核对合成范围"
                            : "核对当前范围后即可合成成片"
                          : "还没有可合成的镜头"}
                </h2>
                <p>
                  {isRunning
                    ? "合成完成后会在此处显示成片预览和下载入口。"
                    : isFailed
                      ? "请先检查任务状态。重试原任务可能产生费用。"
                      : isBlocked
                        ? "请先查看下方阻断问题并完成修复或重试，再开始合成。"
                        : props.shotCount
                          ? `当前合成范围包含 ${selectedShotIds.length} / ${scopedShots.length} 个镜头。`
                          : "先在分镜与制作阶段完成镜头准备，再回来合成成片。"}
                </p>
              </div>
              {renderButton}
            </section>
          ) : null}

          {isBlocked && (
              <section className="production-readiness" aria-label={strings.readinessTitle}>
                <div className="section-heading">
                  <RefreshCw aria-hidden="true" size={16} />
                  <h2>{strings.readinessTitle}</h2>
                </div>
                <p data-state="blocked">{strings.readinessBlocked}</p>
                <ul className="production-readiness-list">
                  {blockers.map((blocker, index) => (
                    <li key={`${blocker.code}:${blocker.shot_id ?? index}`}>
                      <span>{blocker.message}</span>
                      {blocker.retryable && blocker.task_id && blocker.task_item_id && props.onRetryTaskItem ? (
                        <button
                          className="secondary-button"
                          disabled={retryingItemId !== null}
                          onClick={() => { void retryTask(blocker.task_id as string, blocker.task_item_id as string); }}
                          type="button"
                        >
                          <RefreshCw aria-hidden="true" size={14} />
                          {retryingItemId === blocker.task_item_id ? strings.retryingTaskAction : strings.retryTaskAction}
                        </button>
                      ) : null}
                    </li>
                  ))}
                </ul>
              </section>
          )}

          {showActiveProgress ? (
            <JobProgress
              activeJob={activeJob}
              connectionState={props.connectionState}
              events={props.events}
              refreshing={props.refreshing}
              rendering={props.rendering}
              strings={strings.jobProgress}
              onRefresh={refresh}
            />
          ) : null}

          {scopedShots.length > 0 ? (
            <details
              className={styles.disclosure}
              open={rangeOpen || selectionEmpty}
              onToggle={(event) => setRangeOpen(event.currentTarget.open)}
            >
              <summary className={styles.disclosureSummary}>
                <ChevronRight aria-hidden="true" className={styles.chevron} size={16} />
                <SlidersHorizontal aria-hidden="true" size={15} />
                <span className={styles.summaryTitle}>调整合成范围</span>
                <span className={styles.summaryMeta}>
                  {selectionEmpty ? "未选择镜头" : `已选 ${selectedShotIds.length} / ${scopedShots.length}`}
                </span>
              </summary>
              <div className={styles.disclosureBody}>
                <ShotSelectionPanel
                  disabled={isRunning || submitting || preparing || Boolean(confirmation)}
                  onSelectAll={() => setSelectedShotIds(scopedShots.map((shot) => shot.id))}
                  onToggle={toggleShot}
                  selectedShotIds={selectedShotIds}
                  shots={scopedShots}
                  strings={strings.shotSelection}
                />
              </div>
            </details>
          ) : null}

          <details className={styles.disclosure}>
            <summary className={styles.disclosureSummary}>
              <ChevronRight aria-hidden="true" className={styles.chevron} size={16} />
              <span className={styles.summaryTitle}>制作记录</span>
              <span className={styles.summaryMeta}>
                {consistencyIssueCount > 0
                  ? `技术文件 · 一致性检查（${consistencyIssueCount} 项）`
                  : "技术文件 · 日志 · 一致性检查"}
              </span>
            </summary>
            <div className={`${styles.disclosureBody} ${styles.recordsBody}`}>
              {!showActiveProgress ? (
                <JobProgress
                  activeJob={activeJob}
                  connectionState={props.connectionState}
                  events={props.events}
                  refreshing={props.refreshing}
                  rendering={props.rendering}
                  strings={strings.jobProgress}
                  onRefresh={refresh}
                />
              ) : null}
              {props.finalPath && !props.finalPath.startsWith("local://media/") && (
                <p className="final-path" style={{ overflowWrap: "anywhere" }}>
                  {props.finalPath}
                </p>
              )}
              <WorkflowArtifacts
                artifacts={props.workflowArtifacts}
                shotSummary={props.production?.shot_summary ?? null}
                strings={strings.workflowArtifacts}
              />
              <ConsistencyPanel report={props.consistencyReport} strings={strings.consistency} />
            </div>
          </details>
        </main>
      </div>

      <div className={`${styles.commandBar} production-command-area`}>
        <div>
          <strong>{output ? `${output.resolution} · ${output.aspect_ratio} · ${output.format.toUpperCase()}` : strings.outputPending}</strong>
          <span>{strings.billingBoundary}</span>
        </div>
        <CommandErrorNotice error={commandError} />
        {props.onRetryTaskItem && isFailed && activeJob?.task_item_id && activeJob.retryable && !blockers.some(b => b.task_item_id === activeJob.task_item_id) ? (
          <button
            className="secondary-button"
            disabled={retryingItemId !== null}
            onClick={() => { void retryTask(activeJob.id, activeJob.task_item_id as string); }}
            type="button"
          >
            <RefreshCw aria-hidden="true" size={16} />
            {retryingItemId ? strings.retryingTaskAction : strings.retryTaskAction}
          </button>
        ) : null}
        {hasFinalVideo && renderButton}
      </div>

      {confirmation ? (
        <Dialog
          closeDisabled={submitting}
          labelledBy="production-confirm-title"
          onClose={closeConfirmation}
          open
          openerRef={triggerRef}
          title={remaking ? strings.confirmation.remakeTitle : strings.confirmation.title}
        >
          <ConfirmationContent
            preparation={confirmation}
            remaking={remaking}
            submitting={submitting}
            strings={strings.confirmation}
            onCancel={closeConfirmation}
            onConfirm={() => { void handleRender(confirmation.selected_shot_ids ?? selectedShotIds); }}
          />
        </Dialog>
      ) : null}
    </section>
  );
}
