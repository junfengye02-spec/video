import { useEffect, useMemo, useRef, useState } from "react";
import { ChevronDown } from "lucide-react";
import { ApiError, httpClient } from "../../platform/http/HttpClient";
import { Button, SelectMenu } from "../../shared/ui";
import { episodeSource, type ParsedScript, parseScript } from "./scriptImport";
import styles from "./EpisodeCreate.module.css";
import local from "./ScriptCompletion.module.css";

export type ManualCheck = "idle" | "checking" | "decision" | "uncertain";

interface Props {
  script: string;
  parsed: ParsedScript;
  model: string;
  disabled: boolean;
  reviewed: boolean[];
  onApply: (next: string) => void;
  onReviewed: (index: number, source: ParsedScript) => void;
  onStatus: (status: ManualCheck) => void;
}

interface Preview {
  findings: Array<{line: number; reason: string; addition: string}>;
  candidate: string;
}

function check(text: string): string {
  if (!text.trim() || /^(?:#{1,6}\s+)?第\s*[零〇一二三四五六七八九十百千两\d０-９]+\s*集[^\n]*$/.test(text.trim())) {
    return "请核对本集正文";
  }
  let emptyCue = false;
  for (const line of text.split(/\r\n?|\n/)) {
    const value = line.trim();
    if (/^[【（\[]?\s*(待补(?:全|充|写)?|此处待补|缺失|缺对白|TODO)\s*[】）\]]?$/i.test(value)) {
      return "发现待补段落";
    }
    if (/^(?!场景|时间|地点|人物|出场角色|正文|剧本正文|剧情大纲|故事大纲)[^\s：:，。！？]{1,18}\s*[:：]$/.test(value)) {
      emptyCue = true;
    }
  }
  if (emptyCue) return "请核对空白台词";
  return "";
}

function explain(error: unknown) {
  if (error instanceof ApiError) {
    if (error.status === 402) return "文本模型余额不足，原文已保留。";
    if (error.status === 409) return "该次文本请求正在核对，请稍后重查。";
    if (error.status === 422) return "请核对剧本长度和导演文本模型。";
    if (error.code === "provider_result_unavailable") return "没有取得可用的建议，原文已保留。";
  }
  return "暂时无法获取补全建议，原文已保留。";
}

export function ScriptCompletion({ script, parsed, model, disabled, reviewed, onApply, onReviewed, onStatus }: Props) {
  const {episodes, cast, outline, notes} = parsed;
  const warnings = useMemo(() => episodes.map(e => check(e.script)), [episodes]);
  const first = warnings.findIndex(Boolean);
  const [selected, setSelected] = useState<number>();
  const index = selected !== undefined && selected < episodes.length ? selected : Math.max(0, first);
  const episode = useMemo(() => episodeSource(script, index), [script, index]);
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<{body: string; message: string; uncertain: boolean}>();
  const [result, setResult] = useState<{body: string; model: string; data: Preview}>();
  const key = useRef({body: "", value: ""});
  const submitting = useRef(false);
  const context = episodes[index].context?.replace(/\r\n?/g, "\n");
  const endOfContext = context ? episode.source.indexOf(context) + context.length : 0;
  const body = {
    model, episode: index + 1, script: episode.source, cast, outline, notes, outline_only: episode.outlineOnly,
    first_body_line: context ? episode.source.slice(0, endOfContext).split("\n").length + 1 : 1,
    max_added_chars: episode.outlineOnly ? 10000 : Math.max(0, 10000 - Array.from(episodes[index].script).length),
  };
  const serialized = JSON.stringify(body);
  const suggestion = result?.body === serialized ? result.data : undefined;
  const replacement = suggestion && suggestion.candidate !== episode.source ? episode.replace(suggestion.candidate) : "";
  const preview = useMemo(() => replacement ? parseScript(replacement, parsed.title) : null, [replacement, parsed.title]);
  const mismatch = preview && (preview.episodes.length !== episodes.length ||
    preview.episodes[index].context !== episodes[index].context ||
    (!episode.outlineOnly && (preview.cast !== cast || preview.outline !== outline || preview.notes !== notes)) ||
    Array.from(preview.episodes[index].script).length > 10000);
  const count = warnings.filter(Boolean).length;
  const missing = !model || (!episode.source.trim() && !outline) || Array.from(episode.source).length > 17000
    || index >= 300 || Array.from(cast).length > 12000 || Array.from(outline).length > 12000 || Array.from(notes).length > 6000;
  const stale = result && !suggestion;
  const decide = !!(replacement || suggestion?.findings.length);
  const waiting = failure?.body === serialized && failure.uncertain;
  const status: ManualCheck = pending ? "checking" : decide ? "decision" : waiting ? "uncertain" : "idle";
  useEffect(() => { onStatus(status); }, [status, onStatus]);
  const hint = pending ? "检查中" : decide ? "待确认" : waiting ? "结果待核对" : reviewed[index] ? "已核对" :
    episode.outlineOnly ? "识别到大纲，可扩写正文" :
    count && episodes.length > 1 ? `${count} 集需核对` : warnings[index];

  async function review() {
    if (submitting.current || disabled || missing || decide) return;
    submitting.current = true;
    setPending(true);
    setSelected(index);
    setFailure(undefined);
    setResult(undefined);
    try {
      if (serialized !== key.current.body) key.current = {body: serialized, value: crypto.randomUUID()};
      const data = await httpClient.json<Preview>("/api/script-completion/preview", {
        method: "POST", body: {...body, idempotency_key: key.current.value},
      });
      setResult({body: serialized, model, data});
      if (!data.findings.length && data.candidate === episode.source) onReviewed(index, parsed);
      key.current.body = "";
    } catch (error) {
      if (error instanceof ApiError && (error.status === 402 || error.status === 410 || error.code === "provider_result_unavailable")) {
        key.current.body = "";
      }
      const uncertain = !(error instanceof ApiError) || error.status === 409 || (error.status >= 500 && !!key.current.body);
      setFailure({ body: serialized, message: explain(error), uncertain });
    } finally {
      setPending(false);
      submitting.current = false;
    }
  }

  if (!script.trim()) return null;
  return <details className={styles.scopeDetails}>
    <summary className={styles.scopeSummary}>
      <span className={styles.scopeSummaryText}>剧本检查与补全{hint && ` · ${hint}`}</span>
      <ChevronDown className={styles.chevron} size={14} aria-hidden />
    </summary>
    <div className={styles.scopeBody}>
      {episodes.length > 1 && <SelectMenu label="检查分集" disabled={disabled || pending || decide || waiting} value={String(index)}
        options={warnings.map((warning, i) => ({value: String(i), label: `第 ${i + 1} 集${warning ? " · " + warning : ""}`}))}
        onValueChange={v => { setSelected(Number(v)); setFailure(undefined); setResult(undefined); }} />}
      <small className={styles.help}>手动检查本集会立即按 {model} 文本用量计费。采用前不会修改原文。</small>
      {missing && <small className={styles.helpError}>请选择补全模型并提供本集正文或大纲，含人物资料的单集原文最多 17000 字。</small>}
      {!decide && <div className={styles.scopeActions}>
        <Button type="button" disabled={pending || disabled || missing} onClick={() => void review()}>
          {pending ? "检查中…" : waiting ? "重试本次检查" : episode.outlineOnly ? "起草本集正文" : "检查并给出建议"}
        </Button>
      </div>}
      {failure?.body === serialized && <small role="alert" className={styles.helpError}>{failure.message}</small>}
      {stale && <small role="status" className={styles.help}>
        {result.model === model ? "原文已变更，请重新检查。" : "补全模型已更换，旧草稿已失效。"}
      </small>}
      {suggestion && <>
        {suggestion.findings.length === 0 && <small role="status" className={styles.help}>未发现需要补写的内容。</small>}
        {suggestion.findings.map(item => <div className={local.finding} key={item.line}>
          <strong>本集第 {item.line} 行</strong>　{item.reason}
          {item.addition && <p>{item.addition}</p>}
        </div>)}
        {replacement && <>
          <div className={local.comparison}>
            <div><strong>原文</strong><pre>{episode.source}</pre></div>
            <div><strong>补全草稿</strong><pre>{suggestion.candidate}</pre></div>
          </div>
          {mismatch && <small role="alert" className={styles.helpError}>草稿会改变分集、人物资料或使正文超过 10000 字，请手动调整原文。</small>}
        </>}
        {decide && <>
          <small className={styles.help}>选择后，本集剧本、资料及补全模型不变时，制作将跳过自动补全。</small>
          <div className={styles.scopeActions}>
            {preview && <Button type="button" disabled={disabled || !!mismatch} onClick={() => {
              onApply(replacement);
              onReviewed(index, preview);
              setResult(undefined);
            }}>采用本集草稿</Button>}
            <Button type="button" disabled={disabled} variant="ghost" onClick={() => {
              onReviewed(index, parsed);
              setResult(undefined);
            }}>保留原文</Button>
          </div>
        </>}
      </>}
    </div>
  </details>;
}
