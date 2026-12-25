import { Boxes, CheckSquare, Search, Sparkles, Upload } from "lucide-react";
import { useEffect, useState } from "react";
import { AssetDetailDrawer } from "../../components/resources/AssetDetailDrawer";
import { AssetGenerationDrawer } from "../../components/resources/AssetGenerationDrawer";
import { AssetGrid } from "../../components/resources/AssetGrid";
import { AssetUploadDrawer } from "../../components/resources/AssetUploadDrawer";
import { CommandErrorNotice } from "../../components/feedback/DomainErrorBoundary";
import { GenerationModelPicker } from "../generation/GenerationModelPicker";
import { getStrings } from "../../i18n";
import { Dialog } from "../../shared/ui/Dialog";
import { SelectMenu } from "../../shared/ui";
import styles from "./ResourceLibrary.module.css";
import { useResourceLibraryController } from "./model/useResourceLibraryController";
import type { ResourceLibraryControllerProps } from "./model/resourceLibraryTypes";

export function ResourceLibraryScreen(props: ResourceLibraryControllerProps) {
  const controller = useResourceLibraryController(props);
  const {
    strings, view, setView, query, setQuery, kind, setKind, sourceType, setSourceType,
    panel, panelOpenerRef, projectAssetIds, filteredAssets, selectedAsset, selectedGenerationAsset,
    selectableIds, selectedResourceIds, latestResourceItems, retryingItemId,
    loadingScope, listError, operationPending, addingAssetId, binding, bindingError, generationPending,
    generationError, optimizationPending, optimizationError, libraryCommandError,
    generationPreferences, shots, consistencyReport, currentShotId, onGenerateImages,
    openDetail, openUpload, openGenerate, closePanel, handleBind, handleUpload,
    handleGenerate, handleOptimizePrompt, handleOptimizationInputChange,
    handleAddToProject, setDrawerDirty,
    setSelectedResourceIds, toggleResourceSelection, toggleAllResources, handleGenerateSelected, handleRetryResource,
  } = controller;
  const availableSelectableIds = [...selectableIds];
  const allAvailableSelected = availableSelectableIds.length > 0
    && availableSelectableIds.every((id) => selectedResourceIds.has(id));
  const missing = filteredAssets.filter(asset => asset.planned && !asset.media_url
    && !asset.reference_images.length && selectableIds.has(asset.id));
  const defaultImageModel = generationPreferences?.image_model || "gpt-image-2";
  const [batchImageModel, setBatchImageModel] = useState(defaultImageModel);
  const [batchMode, setBatchMode] = useState(false);
  const [review, setReview] = useState<string | null>(null);
  const selected = filteredAssets.filter(asset => selectedResourceIds.has(asset.id));
  const replacements = selected.filter(asset => asset.media_url || asset.reference_images.length);
  const linked = shots.filter(shot => replacements.some(asset =>
    shot.asset_ids.includes(asset.id) || asset.shot_ids?.includes(shot.id)));
  const signature = JSON.stringify([props.projectId, batchImageModel, generationPreferences, selected,
    linked.map(shot => [shot.id, shot.version])]);
  const stale = signature !== review || selected.some(asset => !selectableIds.has(asset.id));
  const batchLocked = operationPending || generationPending || review !== null;

  useEffect(
    () => setBatchImageModel(defaultImageModel),
    [defaultImageModel, props.projectId],
  );

  useEffect(() => {
    setBatchMode(false);
    setReview(null);
  }, [props.projectId]);

  const toggleBatchMode = () => {
    setSelectedResourceIds(new Set());
    setBatchMode(!batchMode);
  };

  const hasSelection = selectedResourceIds.size > 0;

  return (
    <section className={`${styles.root} storyboard-panel resource-library`} aria-labelledby="resource-library-title">
      <header className={`${styles.header} section-heading`}>
        <div className={styles.titleGroup}>
          <Boxes aria-hidden="true" size={18} />
          <h1 id="resource-library-title">{strings.title}</h1>
        </div>
        <div className={styles.headerActions}>
          {!batchMode && missing.length > 0 && onGenerateImages && (
            <button type="button" className="primary-button" disabled={batchLocked}
              onClick={() => {
                setSelectedResourceIds(new Set(missing.map(asset => asset.id)));
                setBatchMode(true);
              }}>
              补齐缺少的参考图
            </button>
          )}
          <div className={styles.addGroup} role="group" aria-label="新增资产">
            <button
              className="secondary-button"
              type="button"
              disabled={operationPending}
              onClick={(event) => openUpload(event.currentTarget)}
            >
              <Upload aria-hidden="true" size={15} />
              {strings.uploadResourceAction}
            </button>
            <button
              className={missing.length > 0 ? "secondary-button" : "primary-button"}
              type="button"
              disabled={batchLocked || !onGenerateImages}
              onClick={(event) => openGenerate(event.currentTarget)}
            >
              <Sparkles aria-hidden="true" size={15} />
              生成图片
            </button>
          </div>
          {availableSelectableIds.length > 0 || batchMode ? (
            <button
              className={batchMode ? "secondary-button" : styles.batchToggle}
              type="button"
              aria-pressed={batchMode}
              disabled={batchLocked}
              onClick={toggleBatchMode}
            >
              <CheckSquare aria-hidden="true" size={15} />
              {batchMode ? "完成管理" : "批量管理"}
            </button>
          ) : null}
        </div>
      </header>

      <div className={styles.toolbar}>
        <div className="resource-view-switch" role="group" aria-label={strings.viewLabel}>
          <button type="button" aria-pressed={view === "project"} disabled={operationPending} onClick={() => setView("project")}>{strings.projectView}</button>
          <button type="button" aria-pressed={view === "all"} disabled={operationPending} onClick={() => setView("all")}>{strings.allView}</button>
        </div>
        <div className="resource-form resource-filters" role="search">
          <SelectMenu disabled={operationPending} label={strings.filterLabel} value={kind} onValueChange={setKind} options={[{ value: "all", label: strings.allKindsLabel }, { value: "character", label: strings.kindLabels.character }, { value: "scene", label: strings.kindLabels.scene }, { value: "prop", label: strings.kindLabels.prop }]} />
          <SelectMenu disabled={operationPending} label={strings.sourceFilterLabel} value={sourceType} onValueChange={setSourceType} options={[{ value: "all", label: strings.allSourcesLabel }, { value: "ai_generated", label: strings.sourceLabels.ai_generated }, { value: "upload", label: strings.sourceLabels.upload }]} />
          <label><span>{strings.searchLabel}</span><span className={styles.searchField}><Search aria-hidden="true" size={16} /><input type="search" value={query} disabled={operationPending} placeholder={strings.searchPlaceholder} onChange={(event) => setQuery(event.target.value)} /></span></label>
        </div>
      </div>

      {batchMode ? (
        <div className={styles.batchBar} role="group" aria-label={strings.selectionLabel}>
          <label className={styles.selectAllControl}>
            <input
              type="checkbox"
              checked={allAvailableSelected}
              disabled={batchLocked || !selectableIds.size}
              aria-label={allAvailableSelected ? strings.deselectAllAction : strings.selectAllAction}
              onChange={toggleAllResources}
            />
            <span>{strings.selectedResourceCount(selectedResourceIds.size)}</span>
          </label>
          {hasSelection ? (
            <div className={styles.batchControls}>
              <div className={styles.batchModel}>
                <GenerationModelPicker
                  capability="image"
                  disabled={batchLocked || !onGenerateImages}
                  label={strings.batchModelLabel}
                  required
                  strings={getStrings("zh").modelCatalog}
                  value={batchImageModel}
                  onChange={setBatchImageModel}
                />
              </div>
              <button
                className="primary-button"
                type="button"
                disabled={!batchImageModel.trim() || batchLocked || !onGenerateImages}
                onClick={() => setReview(signature)}
              >
                <Sparkles aria-hidden="true" size={15} />
                {generationPending ? strings.submittingBatchAction : strings.generateSelectedAction}
              </button>
            </div>
          ) : null}
        </div>
      ) : null}

      <div className={`resource-layout ${styles.content}`}>
        <div className="resource-results">
          {loadingScope === view ? <p role="status">{strings.loadingAssets}</p> : null}
          {listError ? <p role="alert">{listError}</p> : null}
          <CommandErrorNotice error={libraryCommandError} />
          {panel.mode !== "generate" ? <CommandErrorNotice error={generationError} /> : null}
          <AssetGrid
            assets={filteredAssets}
            addingAssetId={addingAssetId}
            disabled={operationPending}
            projectAssetIds={projectAssetIds}
            selectedAssetIds={selectedResourceIds}
            selectionEnabled={batchMode}
            selectableIds={selectableIds}
            selectionLocked={batchLocked}
            taskItemsByAssetId={latestResourceItems}
            retryingItemId={retryingItemId}
            showAddActions={view === "all"}
            shots={shots}
            strings={strings}
            onAdd={(assetId) => void handleAddToProject(assetId)}
            onGenerate={(assetId, opener) => openGenerate(opener, assetId)}
            onRetry={props.onRetryTaskItem ? handleRetryResource : undefined}
            onToggleSelection={toggleResourceSelection}
            onSelect={openDetail}
          />
        </div>
      </div>

      {review !== null && (
        <Dialog title="确认生成参考图" open onClose={() => setReview(null)}>
          <p>使用 {batchImageModel} 为所选资产各生成 1 张图，图片生成将按实际用量计费。</p>
          {stale ? <p role="alert">资产或制作设置已变化，请返回重新确认。</p> : (
            <>
              <ul className={styles.reviewList}>
                {selected.map(asset => <li key={asset.id}>
                  {asset.label} · {replacements.includes(asset) ? "重做已有参考图" : "新增参考图"}
                </li>)}
              </ul>
              {replacements.length > 0 && (
                <p>重做会替换已有参考图。{linked.length
                  ? "需复核关联分镜与视频单元：" + linked.map(shot => "第 " + shot.index + " 镜").join("、")
                  : "当前没有关联分镜。"}不会自动重拍视频。</p>
              )}
            </>
          )}
          <div className={styles.headerActions}>
            <button className="secondary-button" type="button" onClick={() => setReview(null)}>取消</button>
            <button className="primary-button" type="button"
              disabled={stale || !hasSelection || operationPending || generationPending || !onGenerateImages}
              onClick={() => {
                setReview(null);
                void handleGenerateSelected(batchImageModel.trim());
              }}>确认生成 {selectedResourceIds.size} 张参考图</button>
          </div>
        </Dialog>
      )}
      {selectedAsset ? <AssetDetailDrawer asset={selectedAsset} binding={binding} bindingError={bindingError} canBind={projectAssetIds.has(selectedAsset.id) && !selectedAsset.planned} consistencyReport={consistencyReport} currentShotId={currentShotId} panelLocked={operationPending} returnFocusRef={panelOpenerRef} shots={shots} strings={strings} onBind={(bind) => void handleBind(bind)} onUploadReference={() => openUpload(panelOpenerRef.current as HTMLButtonElement, selectedAsset.id)} onClose={closePanel} /> : null}
      {panel.mode === "upload" ? <AssetUploadDrawer key={panel.assetId ?? "manual"} busy={operationPending} error={controller.uploadError} resource={panel.assetId ? selectedAsset ?? props.assets.find((asset) => asset.id === panel.assetId) : undefined} returnFocusRef={panelOpenerRef} strings={strings} onClose={closePanel} onDirtyChange={setDrawerDirty} onSubmit={handleUpload} /> : null}
      {panel.mode === "generate" ? <AssetGenerationDrawer key={selectedGenerationAsset?.id ?? "manual"} busy={generationPending} error={optimizationError ?? generationError} optimizing={optimizationPending} generationPreferences={generationPreferences} initialDescription={selectedGenerationAsset?.description} initialKind={selectedGenerationAsset?.kind} initialLabel={selectedGenerationAsset?.label} initialPrompt={selectedGenerationAsset?.prompt} prefillNotice={selectedGenerationAsset ? strings.plannedPrefillNotice : undefined} returnFocusRef={panelOpenerRef} strings={strings} title={selectedGenerationAsset ? strings.generatePlannedTitle(selectedGenerationAsset.label) : undefined} onClose={closePanel} onDirtyChange={setDrawerDirty} onOptimizationInputChange={handleOptimizationInputChange} onOptimizePrompt={props.onOptimizeImagePrompt ? handleOptimizePrompt : undefined} onSubmit={handleGenerate} /> : null}
    </section>
  );
}
