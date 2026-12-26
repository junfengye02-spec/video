import { useEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, ArrowLeft, ChevronDown, Clapperboard, Upload } from "lucide-react";
import type { VideoModelProfile } from "../../domain/types";
import { getStrings } from "../../i18n";
import { Button, Dialog, SelectMenu, Surface } from "../../shared/ui";
import { GenerationModelPicker } from "../generation/GenerationModelPicker";
import { batches, errorText, parseEpisodes, type Ratio, type Run } from "./episodeBatch";
import { getCleanupSettings } from "../admin/scriptCleanup";
import { parseScript, type ParsedScript } from "./scriptImport";
import { ScriptCompletion, type ManualCheck } from "./ScriptCompletion";
import { readWordScript } from "./wordImport";
import { EpisodeTemplates } from "./EpisodeTemplates";
import { readModels } from "./modelDefaults";
import { RunDashboard } from "./RunDashboard";
import styles from "./EpisodeStudio.module.css";
import createStyles from "./EpisodeCreate.module.css";

type ReviewedEpisode = Pick<ParsedScript, "cast" | "outline" | "notes"> & {
  model: string;
  script: string;
  context?: string;
};

interface Props {
  script: string;
  title: string;
  textModel: string;
  onScript: (value: string) => void;
  onTitle: (value: string) => void;
  onTextModel: (value: string) => void;
  onBack: () => void;
  onCreated?: (run: Run) => void;
}

function formatEpisodeRanges(indices: number[]): string {
  if (!indices.length) return "未选择";
  const sorted = [...indices].sort((a, b) => a - b);
  const ranges: string[] = [];
  let start = sorted[0];
  let end = sorted[0];
  for (let i = 1; i < sorted.length; i++) {
    if (sorted[i] === end + 1) {
      end = sorted[i];
    } else {
      ranges.push(start === end ? `${start + 1}` : `${start + 1}–${end + 1}`);
      start = end = sorted[i];
    }
  }
  ranges.push(start === end ? `${start + 1}` : `${start + 1}–${end + 1}`);
  return `第 ${ranges.join("、")} 集`;
}

export function EpisodeStudio({ script, title, textModel, onScript, onTitle, onTextModel, onBack, onCreated }: Props) {
  const [excluded, setExcluded] = useState<number[]>([]);
  const [concurrency, setConcurrency] = useState(2);
  const [style, setStyle] = useState("");
  const [ratio, setRatio] = useState<Ratio>("9:16");
  const [auto, setAuto] = useState(true);
  const [reviewRequests, setReviewRequests] = useState(false);
  const [references, setReferences] = useState(true);
  const [reuseImportAssets, setReuseImportAssets] = useState(true);
  const [videoProfile, setVideoProfile] = useState<VideoModelProfile | null>(null);
  const [videoModel, setVideoModel] = useState(() => readModels().video);
  const [imageModel, setImageModel] = useState(() => readModels().image);
  const [policy, setPolicy] = useState("director");
  const [seconds, setSeconds] = useState("30");
  const [configuredVideo, setConfiguredVideo] = useState<boolean | null>(null);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [run, setRun] = useState<Run>();

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const startKey = useRef({ body: "", key: "" });
  const submitting = useRef(false);
  const input = useRef<HTMLTextAreaElement>(null);
  const ctaRef = useRef<HTMLButtonElement>(null);

  const [autoComplete, setAutoComplete] = useState(true);
  const [completionOverride, setCompletionOverride] = useState<string>();
  const completionModel = completionOverride ?? textModel;
  const [manualCheck, setManualCheck] = useState<ManualCheck>("idle");
  const [checks, setChecks] = useState<Record<number, ReviewedEpisode>>({});
  const [cleanup, setCleanup] = useState({ enabled: false, model: "gpt-6.3-astra" });
  const [preview, setPreview] = useState(0);
  const editedCleanup = useRef(false);
  useEffect(() => {
    const abort = new AbortController();
    void getCleanupSettings(abort.signal).then(defaults => {
      if (!abort.signal.aborted && !editedCleanup.current && defaults?.model && typeof defaults.enabled === "boolean") {
        setCleanup(defaults);
      }
    }).catch(() => { /* No automatic paid step when the site default is unavailable. */ });
    return () => abort.abort();
  }, []);
  const parsed = useMemo(() => parseScript(script, title), [script, title]);
  const { episodes, cast, outline, notes } = parsed;
  const current = episodes[preview] ? preview : 0;
  const parts = [
    cast && "人物小传", outline && "剧情大纲", notes && "剧本资料",
    episodes.some(e => e.context) && "分集人物", "正文",
  ].filter(Boolean);
  const multiple = episodes.length > 1;
  const selectedIndices = multiple
    ? episodes.map((_, i) => i).filter(i => !excluded.includes(i))
    : [0];
  // The generation input for one episode is independent of its neighbours.
  // Changing shared character notes, the outline or the model invalidates the review.
  const reviewed = episodes.map((episode, i) => {
    const prior = checks[i];
    return prior?.model === completionModel && prior.script === episode.script && prior.context === episode.context &&
      prior.cast === cast && prior.outline === outline && prior.notes === notes;
  });
  function markReviewed(index: number, source: ParsedScript) {
    const {script, context} = source.episodes[index];
    setChecks(previous => ({ ...previous, [index]: {
      script, context, model: completionModel, cast: source.cast, outline: source.outline, notes: source.notes,
    }}));
  }
  const selectedCount = selectedIndices.length;
  const reviewedCount = selectedIndices.filter(i => reviewed[i]).length;
  const toCheck = selectedCount - reviewedCount;
  const rangeLabel = formatEpisodeRanges(selectedIndices);
  const shortRange = rangeLabel.length > 24 ? `已选 ${selectedCount} 集` : rangeLabel;
  const lengths = useMemo(() => episodes.map(e => Array.from(e.script).length), [episodes]);
  const invalid = lengths.findIndex(length => !length || length > 10000);
  let scriptProblem = "";
  if (Array.from(cast).length > 12000 || Array.from(outline).length > 12000 || Array.from(notes).length > 6000
    || episodes.some(e => e.context && Array.from(e.context).length > 6000)) {
    scriptProblem = "人物小传与大纲各限 12000 字，其他资料和单集人物介绍各限 6000 字。";
  } else if (episodes.length > 300) scriptProblem = "每批最多 300 集。";
  else if (invalid >= 0 && multiple) {
    scriptProblem = `第 ${invalid + 1} 集${lengths[invalid] ? "超过 10000 字" : "缺少剧本内容"}。`;
  } else if (script.trim() && !lengths[0]) scriptProblem = "缺少剧本正文。";
  else if (lengths[0] > 10000) scriptProblem = "剧本不能超过 10000 字。";
  const parsedSeconds = Number(seconds);
  const validSeconds = policy === "director" || (Number.isInteger(parsedSeconds) && parsedSeconds >= 1 && parsedSeconds <= 7200);
  const staged = !auto || reviewRequests;
  const picker = { strings: getStrings("zh").modelCatalog, compact: false, required: true, disabled: busy };

  const checkBlock = manualCheck === "checking" ? "正在检查剧本，请稍候"
    : autoComplete && manualCheck === "decision" ? "请在「剧本检查与补全」中选择采用草稿或保留原文"
    : autoComplete && manualCheck === "uncertain" ? "上次检查结果未确认，请重试检查或关闭自动补全"
    : autoComplete && !completionModel.trim() ? "请选择补全模型" : "";
  const blockReason = checkBlock || (selectedCount === 0
    ? "请至少选择 1 集"
    : !script.trim()
      ? "请先粘贴或导入剧本"
      : scriptProblem
        ? scriptProblem
        : !validSeconds
          ? "请填写 1 至 7200 之间的秒数"
          : auto && configuredVideo !== true
            ? configuredVideo === null ? "正在检查视频模型，若无法加载请检查高级设置" : "请在高级设置中选择已配置时长的视频模型"
            : "");

  const ctaLabel = selectedCount === 0
    ? "请选择分集"
    : !auto
      ? (selectedCount > 1 ? `生成方案 · ${selectedCount} 集` : "生成方案")
      : reviewRequests
        ? (selectedCount > 1 ? `准备视频 · ${selectedCount} 集` : "准备视频")
        : (selectedCount > 1 ? `一键成片 · ${selectedCount} 集` : "一键成片");

  const dialogTitle = !auto
    ? "确认生成方案"
    : reviewRequests
      ? "确认准备视频"
      : "确认一键成片";

  const confirmAction = !auto ? "确认生成方案" : reviewRequests ? "确认并准备" : multiple ? "确认并生成" : "确认生成";
  const confirmLabel = multiple ? `${confirmAction}${auto ? " " : " · "}${selectedCount} 集` : confirmAction;

  const durationSummary = policy === "director"
    ? "导演安排"
    : policy === "strict"
      ? `严格 ${parsedSeconds || 0} 秒`
      : `目标 ${parsedSeconds || 0} 秒（最多自动延长 10%）`;

  const steps: string[] = [];
  if (autoComplete) {
    if (toCheck) steps.push(`检查并自动补全${multiple ? "所选 " + toCheck + " 集" : "剧本"}（${completionModel}，按文本用量计费）`);
    if (reviewedCount) steps.push(`${multiple ? reviewedCount + " 集" : "剧本"}已手动核对，不重复补全或收取补全费用`);
  } else {
    steps.push("自动补全已关闭，按编辑框中的剧本制作");
  }
  if (cleanup.enabled) steps.push(`按集标注场景和对白（${cleanup.model}，按文本用量计费）`);
  steps.push(`规划资产与分镜（${textModel}）`);
  if (!auto) {
    steps.push("先审核分镜和资产清单，确认后再继续");
  }
  if (references) {
    steps.push(`准备角色、场景与道具参考图（${imageModel}）`);
  }
  if (reviewRequests) {
    steps.push("生成视频前暂停，等待你确认");
  }
  steps.push(`生成视频并合成为成片（${videoModel}）`);

  async function importScript(file?: File) {
    if (!file || busy) return;
    const word = /\.docx?$/i.test(file.name);
    if (!word && file.size > 12_000_000) { setError("文件超过 12 MB，请分段导入。"); return; }
    setBusy(true);
    try {
      const text = (word ? await readWordScript(file) : await file.text()).replace(/\r\n?/g, "\n").replace(/^\uFEFF/, "");
      if (!text.trim() || text.includes("\0") || text.includes("\uFFFD")) {
        setError("请使用非空的 UTF-8 文本剧本。"); return;
      }
      if (script.trim() && !window.confirm("导入文件会替换现在的剧本，继续吗？")) return;
      onScript(text);
      const detected = parseScript(text, "").title;
      if (!title.trim()) onTitle((detected === "新剧本" ? file.name.replace(/\.(txt|md|docx)$/i, "").replace(/\s*[(（]\d+[)）]$/, "") : detected).slice(0, 230));
      setPreview(0);
      setExcluded([]); setError("");
    } catch (reason) {
      setError(word && reason instanceof Error ? reason.message : "无法读取文件，请粘贴剧本。");
    } finally {
      setBusy(false);
    }
  }

  async function perform(request: () => Promise<Run>) {
    if (submitting.current) return;
    submitting.current = true;
    setBusy(true);
    setError("");
    try {
      const created = await request();
      setConfirmOpen(false);
      if (onCreated) onCreated(created); else setRun(created);
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      setBusy(false);
      submitting.current = false;
    }
  }

  function requestConfirm() {
    if (!script.trim() || scriptProblem) {
      input.current?.focus();
      return;
    }
    if (blockReason || busy) return;
    setError("");
    editedCleanup.current = true;
    setConfirmOpen(true);
  }

  function confirmStart() {
    if (submitting.current || busy || blockReason) return;
    const body = {
      project_title: parsed.title,
      ...(cast || outline || notes ? { script_info: { cast, outline, notes } } : {}),
      ...(cleanup.enabled ? { cleanup_model: cleanup.model } : {}),
      ...(autoComplete ? { completion_model: completionModel } : {}),
      episodes: episodes.map((ep, i) => ({
        ...ep, selected: !multiple || !excluded.includes(i),
        ...(autoComplete && reviewed[i] ? { completion_reviewed: true } : {}),
      })),
      style,
      ratio,
      auto,
      references,
      reuse_import_assets: reuseImportAssets,
      review_requests: reviewRequests,
      allow_longer: policy !== "strict",
      concurrency: multiple ? Math.min(concurrency, episodes.length) : 1,
      duration_policy: policy,
      duration_seconds: policy === "director" ? null : parsedSeconds,
      video_model: videoModel,
      image_model: imageModel,
      text_model: textModel,
    };
    const key = JSON.stringify(body);
    if (startKey.current.body !== key) startKey.current = { body: key, key: crypto.randomUUID() };
    void perform(() => batches.start({ ...body, idempotency_key: startKey.current.key }));
  }

  function selectStagedMode() {
    if (!staged) {
      setAuto(false);
    }
  }

  if (run) {
    return <div className={styles.studio}>
      <header className={styles.header}>
        <div className={styles.brand}>
          <span className={styles.brandMark} aria-hidden><Clapperboard size={16} /></span>
          <strong className={styles.brandTitle}>剧本成片</strong>
        </div>
        <Button variant="ghost" icon={<ArrowLeft size={15} />} disabled={busy} onClick={() => {
          setRun(undefined); setError("");
          startKey.current = { body: "", key: "" };
        }}>返回剧本</Button>
      </header>
      {error && <div className={styles.alert} role="alert">
        <AlertCircle size={15} aria-hidden />
        <span>{error}</span>
      </div>}
      <RunDashboard id={run.id} initial={run} />
    </div>;
  }

  return <div className={createStyles.create}>
    <header className={createStyles.header}>
      <div className={createStyles.headerLead}>
        <Clapperboard size={16} aria-hidden />
        <span className={createStyles.headerTitle}>剧本成片</span>
      </div>
      <Button variant="ghost" icon={<ArrowLeft size={15} />} disabled={busy} onClick={onBack}>灵感创作</Button>
    </header>

    {error && !confirmOpen && <div className={createStyles.alert} role="alert">
      <AlertCircle size={15} aria-hidden />
      <span>{error}</span>
    </div>}

    <form className={createStyles.form} aria-label="剧本制作设置"
      onSubmit={event => { event.preventDefault(); requestConfirm(); }}>
      <div className={createStyles.layout}>
        <Surface tone="raised" className={createStyles.surface}>
          <div className={createStyles.titleBar}>
            <label className={createStyles.titleField}>
              <span className={createStyles.fieldMuted}>片名</span>
              <input className={createStyles.titleInput} name="title" value={title} disabled={busy}
                onChange={e => onTitle(e.target.value)} maxLength={230} placeholder="新剧本" />
            </label>
            <div className={createStyles.titleTools}>
              <label className={createStyles.importBtn}>
                <Upload size={14} aria-hidden />导入剧本
                <input className="sr-only" type="file" accept=".docx,.txt,.md,text/plain,text/markdown,application/vnd.openxmlformats-officedocument.wordprocessingml.document" disabled={busy}
                  onChange={e => { void importScript(e.target.files?.[0]); e.target.value = ""; }} />
              </label>
            </div>
          </div>

          <div className={createStyles.scriptBlock}>
            <div className={createStyles.scriptHead}>
              <label htmlFor="episode-script-input" className={createStyles.fieldLabel}>剧本内容</label>
              {multiple && <span className={createStyles.countBadge} role="status">已识别 {episodes.length} 集</span>}
            </div>
            <textarea id="episode-script-input" className={createStyles.scriptInput} name="script" ref={input}
              rows={9} value={script} disabled={busy}
              aria-invalid={!!scriptProblem}
              aria-describedby="script-help"
              onChange={e => {
                const next = e.target.value;
                if (excluded.length && parseEpisodes(next, title).length !== episodes.length) setExcluded([]);
                onScript(next);
              }}
              placeholder="粘贴剧本，或导入 Word（.docx）、TXT、Markdown 文件。" />
            <small id="script-help" className={scriptProblem ? createStyles.helpError : createStyles.help} aria-live="polite">
              {scriptProblem || (multiple
                ? "可在原文中调整分集标题，或用单独一行 --- 划分各集。"
                : `${lengths[0]} / 10000 字`)}
            </small>
          </div>

          <div className={createStyles.completion}>
            <div className={createStyles.completionControls}>
              <label className={createStyles.checkRow}>
                <input type="checkbox" checked={autoComplete} disabled={busy}
                  onChange={e => setAutoComplete(e.target.checked)} />
                <span>自动补全剧本</span>
              </label>
              <GenerationModelPicker {...picker} required={autoComplete} capability="text" label="补全模型"
                value={completionModel} disabled={busy || manualCheck === "checking"}
                onChange={value => setCompletionOverride(value === textModel ? undefined : value)} />
            </div>
            <small className={createStyles.help}>
              {autoComplete
                ? `导入和编辑不计费。确认制作后，自动检查${multiple ? "所选分集" : "剧本"}并补写缺失内容，按文本用量计费。`
                : "仅在手动检查时使用补全模型。制作时保留编辑框中的剧本。"}
              {completionOverride === undefined && "补全模型跟随导演，可单独更换。"}
            </small>
            {autoComplete && reviewedCount > 0 && <small role="status" className={createStyles.help}>
              {multiple ? `已选分集中有 ${reviewedCount} 集` : "剧本"}已手动核对，制作时不再补全。
            </small>}
          </div>
          <ScriptCompletion script={script} parsed={parsed} model={completionModel} reviewed={reviewed}
            disabled={busy} onApply={onScript} onReviewed={markReviewed} onStatus={setManualCheck} />

          {parts.length > 1 && <details className={createStyles.scopeDetails}>
            <summary className={createStyles.scopeSummary}>
              <span className={createStyles.scopeSummaryText}>已识别 · {parts.join("、")}</span>
              <ChevronDown size={14} className={createStyles.chevron} aria-hidden />
            </summary>
            <div className={createStyles.parsed}>
              <small className={createStyles.help}>只有正文会拆成镜头。修改上方原文即可更新识别结果。</small>
              {multiple && <SelectMenu label="预览分集" value={String(current)} onValueChange={v => setPreview(Number(v))}
                options={episodes.map((_, i) => ({ value: String(i), label: `第 ${i + 1} 集` }))} />}
              {[["人物小传", cast], ["剧情大纲", outline], ["剧本资料", notes],
                ["分集人物", episodes[current].context], ["正文", episodes[current].script]].map(([name, text]) =>
                text && <div key={name}><strong>{name}</strong><pre>{text}</pre></div>)}
            </div>
          </details>}

          {multiple && <details className={createStyles.scopeDetails}>
            <summary className={createStyles.scopeSummary}>
              <span className={createStyles.scopeSummaryText}>制作范围 · {selectedCount} / {episodes.length} 集（{rangeLabel}）</span>
              <ChevronDown size={14} className={createStyles.chevron} aria-hidden />
            </summary>
            <div className={createStyles.scopeBody}>
              <div className={createStyles.scopeActions}>
                <Button type="button" variant="ghost" disabled={busy} onClick={() => setExcluded([])}>全部选择</Button>
                <Button type="button" variant="ghost" disabled={busy} onClick={() => setExcluded(episodes.slice(1).map((_, i) => i + 1))}>仅首集</Button>
                <Button type="button" variant="ghost" disabled={busy} onClick={() => setExcluded(episodes.map((_, i) => i))}>清空</Button>
                <small className={createStyles.help}>未选集保留在项目中，稍后可继续制作。</small>
              </div>
              <div className={createStyles.scopeList}>
                {episodes.map((e, i) => <div className={createStyles.scopeRow} key={i}>
                  <label className={createStyles.checkRow}>
                    <input type="checkbox" checked={!excluded.includes(i)} disabled={busy}
                      onChange={event => setExcluded(event.target.checked ? excluded.filter(v => v !== i) : [...excluded, i])} />
                    <span className={createStyles.scopeTitle}>第 {i + 1} 集</span>
                  </label>
                  <span className={createStyles.scopeSnippet}>{e.script.slice(0, 48) || "（空白）"}</span>
                  <span className={createStyles.scopeCount}>{lengths[i]} 字</span>
                </div>)}
              </div>
            </div>
          </details>}

          <label className={createStyles.notesBlock}>
            <span className={createStyles.fieldMuted}>创作设定（可选）</span>
            <textarea className={createStyles.notesInput} name="style" maxLength={3000} rows={2} value={style} disabled={busy}
              onChange={e => setStyle(e.target.value)}
              placeholder="角色外观、时代背景、色调、节奏等" />
          </label>
        </Surface>

        <aside className={createStyles.side} aria-label="制作设置">
          <div className={createStyles.sideSection}>
            <div className={createStyles.specGrid}>
              <SelectMenu label="画幅" disabled={busy} value={ratio} onValueChange={setRatio}
                options={(["9:16", "16:9", "1:1", "4:3"] as const).map(value => ({ value, label: value }))} />
              <SelectMenu label={multiple ? "单集时长" : "成片时长"} disabled={busy} value={policy} onValueChange={setPolicy}
                options={[
                  { value: "director", label: "导演安排" },
                  { value: "target", label: "目标时长" },
                  { value: "strict", label: "严格时长" },
                ]} />
              {policy !== "director" && <label className={createStyles.compactField}>
                <span>{multiple ? "每集秒数" : "秒数"}（{policy === "strict" ? "严格控制" : "默认允许略长"}）</span>
                <input className={createStyles.numberInput} name="seconds" value={seconds} type="number"
                  min={1} max={7200} disabled={busy} onChange={e => setSeconds(e.target.value)} />
              </label>}
            </div>
            {videoModel === "lumen-h3-30s-stitch" && (
              <small className={createStyles.help}>
                {videoProfile?.duration_mode === "fixed" && `每个视频单元固定请求 ${videoProfile.fixed_duration_seconds} 秒。`}
                该渠道固定为 720p 档。
              </small>
            )}
            {videoProfile?.duration_mode === "flexible" && videoProfile.step_duration_seconds === 1 && (
              <small className={createStyles.help}>
                单次生成 {videoProfile.min_duration_seconds}–{videoProfile.max_duration_seconds} 秒，按内容时长向上取整到秒。成片可包含多段。
              </small>
            )}
          </div>

          <div className={createStyles.sideSection}>
            <fieldset className={createStyles.fieldset}>
              <legend className={createStyles.legend}>制作方式</legend>
              <div className={createStyles.modeGrid}>
                <button type="button" className={createStyles.modeBtn} disabled={busy}
                  aria-pressed={!staged}
                  onClick={() => { setAuto(true); setReviewRequests(false); }}>
                  自动成片
                </button>
                <button type="button" className={createStyles.modeBtn} disabled={busy}
                  aria-pressed={staged}
                  onClick={selectStagedMode}>
                  分阶段审核
                </button>
              </div>
              {staged && <div className={createStyles.pauseGroup}>
                <label className={createStyles.checkRow}>
                  <input type="checkbox" name="pause_plan" checked={!auto} disabled={busy}
                    onChange={e => setAuto(!e.target.checked)} />
                  <span>先看分镜和资产清单</span>
                </label>
                <label className={createStyles.checkRow}>
                  <input type="checkbox" name="review_requests" checked={reviewRequests} disabled={busy}
                    onChange={e => setReviewRequests(e.target.checked)} />
                  <span>生成视频前让我确认</span>
                </label>
                {auto && reviewRequests && <small className={createStyles.help}>
                  {references ? "确认视频前，文本与参考图将按实际用量计费。" : "确认视频前，文本规划将按实际用量计费。"}
                </small>}
              </div>}
            </fieldset>
          </div>

          <details className={createStyles.advancedDetails}>
            <summary className={createStyles.advancedSummary}>
              <span>高级设置</span>
              <ChevronDown size={14} className={createStyles.chevron} aria-hidden />
            </summary>
            <div className={createStyles.advancedBody}>
              <div>
                <label className={createStyles.checkRow}>
                  <input type="checkbox" disabled={busy} checked={cleanup.enabled} onChange={event => {
                    editedCleanup.current = true;
                    setCleanup({ ...cleanup, enabled: event.target.checked });
                  }} />
                  <span>AI 剧本清洗</span>
                </label>
                <small className={createStyles.help}>分镜前逐集标注场景、说话人和画面字，保留原文。按文本用量计费。</small>
              </div>
              <div className={createStyles.models}>
                {cleanup.enabled && <GenerationModelPicker {...picker} capability="text" label="清洗模型"
                  value={cleanup.model} onChange={model => { editedCleanup.current = true; setCleanup({ ...cleanup, model }); }} />}
                <GenerationModelPicker {...picker} capability="text" label="导演与分镜" value={textModel} onChange={onTextModel} />
                {references && <GenerationModelPicker {...picker} capability="image" label="资产参考图" value={imageModel} onChange={setImageModel} />}
                <GenerationModelPicker {...picker} capability="video" label="分镜视频" value={videoModel} onChange={setVideoModel} onAvailabilityChange={setConfiguredVideo} onProfileChange={setVideoProfile} />
              </div>

              <label className={createStyles.checkRow}>
                <input name="references" type="checkbox" checked={references} disabled={busy}
                  onChange={e => setReferences(e.target.checked)} />
                <span>自动准备参考图</span>
              </label>

              <div>
                <label className={createStyles.checkRow}>
                  <input name="reuse_import_assets" type="checkbox" checked={reuseImportAssets} disabled={busy}
                    onChange={e => setReuseImportAssets(e.target.checked)} />
                  <span>沿用同一剧本的已有资产</span>
                </label>
                <small className={createStyles.help}>仅沿用本账号中分集原稿与设定均匹配的角色造型、场景和道具，不复用旧视频。</small>
              </div>

              {multiple && <SelectMenu label="同时制作上限" disabled={busy} value={String(concurrency)}
                onValueChange={n => setConcurrency(Number(n))}
                options={Array.from({ length: 8 }, (_, i) => ({ value: String(i + 1), label: `${i + 1} 集` }))} />}

              <div className={createStyles.templateWrap}>
                <EpisodeTemplates />
              </div>
            </div>
          </details>
        </aside>
      </div>

      <div className={createStyles.actionBar} role="region" aria-label="生成操作">
        <div className={createStyles.actionMeta}>
          <span className={createStyles.actionSummary}>
            {selectedCount > 0 ? `${multiple ? shortRange + " · " : ""}${ratio} · ${durationSummary}` : "未选择分集"}
          </span>
          <span className={blockReason && script.trim() ? createStyles.actionNoteError : createStyles.actionNote} aria-live="polite">
            {blockReason || "按实际用量计费，余额不足时暂停"}
          </span>
        </div>
        <Button ref={ctaRef} className={createStyles.primaryCta} variant="primary" type="submit"
          disabled={!!blockReason || busy} loading={busy}>
          {ctaLabel}
        </Button>
      </div>
    </form>

    <Dialog open={confirmOpen} title={dialogTitle} closeDisabled={busy} openerRef={ctaRef}
      onClose={() => { if (!busy) setConfirmOpen(false); }}>
      <div className={createStyles.dialogBody}>
        <dl className={createStyles.dialogList}>
          {multiple && <>
            <dt>制作范围</dt>
            <dd>{selectedCount} 集（{rangeLabel}）</dd>
          </>}
          <dt>规格</dt>
          <dd>{ratio} · {durationSummary}</dd>
        </dl>

        <ol className={createStyles.dialogSteps}>
          {steps.map((step, i) => <li key={i}>{step}</li>)}
        </ol>

        <div className={createStyles.billingNotice}>
          按实际用量计费，余额不足时暂停。
          {auto && reviewRequests && `生成视频前，文本${references ? "与参考图" : ""}会按实际用量计费。`}
        </div>

        {error && <div className={createStyles.alert} role="alert">
          <AlertCircle size={15} aria-hidden />
          <span>{error}</span>
        </div>}

        <div className={createStyles.dialogActions}>
          <Button type="button" variant="ghost" disabled={busy} onClick={() => setConfirmOpen(false)}>返回修改</Button>
          <Button type="button" variant="primary" disabled={busy || !!blockReason} loading={busy}
            onClick={confirmStart}>
            {confirmLabel}
          </Button>
        </div>
      </div>
    </Dialog>
  </div>;
}
