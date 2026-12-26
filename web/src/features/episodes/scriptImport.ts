type EpisodeText = { title: string; script: string; context?: string };

export interface ParsedScript {
  title: string;
  cast: string;
  outline: string;
  notes: string;
  episodes: EpisodeText[];
}

const heading = /^(?:#{1,6}\s+)?第\s*[零〇一二三四五六七八九十百千两\d０-９]+\s*集(?=[\s：:·、—《（(【-]|$)/;
const castHeading = /^(?:人物小传|人物清单|人物介绍|角色小传|角色介绍|角色设定|人物设定|角色清单|主要人物)(?:及.*)?$/;
const outlineHeading = /^(?:\d+字)?(?:故事梗概|剧情梗概|故事大纲|剧情大纲|故事简介|剧情简介|主线|剧情主线|大纲)$/;
const contextHeading = /^(?:出场人物(?:及背景)?|本集人物(?:及背景)?|人物背景|出场角色)$/;
const bodyHeading = /^(?:【(?:剧本)?正文】|(?:剧本)?正文(?:[：:]|$))/;

function label(line: string) {
  return line.trim().replace(/^#{1,6}\s*/, "").replace(/^[一二三四五六七八九十\d]+[、.．]\s*/, "")
    .replace(/^【|[】：:]$/g, "").trim();
}

function frontMatter(lines: string[], newline: string) {
  const first = lines.find(line => line.trim())?.trim() ?? "";
  const name = first.match(/^(?:男频|女频|(?:短剧名称|剧名|片名|剧本名称)\s*[:：]\s*)?《([^》]+)》/)?.[1]
    ?? first.match(/^(?:短剧名称|剧名|片名|剧本名称)\s*[:：]\s*(.+)/)?.[1];
  const sections = { cast: [] as string[], outline: [] as string[], notes: [] as string[] };
  let section: keyof typeof sections = "notes";
  for (const line of lines) {
    const key = label(line);
    if (castHeading.test(key)) section = "cast";
    else if (outlineHeading.test(key)) section = "outline";
    else if (/^(?:赛道|总集数|类型|备用名|题材|集数|时长|剧名|片名|作者)\s*[:：]/.test(key)) section = "notes";
    sections[section].push(line);
  }
  const cast = sections.cast.join(newline).trim();
  const outline = sections.outline.join(newline).trim();
  const notes = sections.notes.join(newline).trim();
  const plainTitle = (cast || outline) && notes.startsWith(first) && /^[^：:【]{1,60}$/.test(first);
  return { cast, outline, notes, title: name || (plainTitle ? first : "") };
}

function episodeText(lines: string[], title: string, newline: string): EpisodeText {
  const start = lines.findIndex(line => line.trim() && !heading.test(line.trim()));
  let context = "";
  if (start >= 0 && contextHeading.test(label(lines[start]))) {
    let end = lines.findIndex((line, i) => i > start && bodyHeading.test(line.trim()));
    if (end < 0) {
      // Without a body marker, only consume the opening block of name/biography pairs.
      end = start + 1;
      const names = new Set<string>();
      while (end < lines.length) {
        const row = lines[end].trim();
        if (!row) {
          if (names.size) break;
          end++;
          continue;
        }
        const name = row.match(/^([^：:，。！？\s]{1,18})[：:]/)?.[1];
        if (!name || names.has(name) || /^(?:场景|地点|时间|旁白|画外音|字幕|人物)$/.test(name)) break;
        names.add(name);
        end++;
      }
      if (!names.size || !lines.slice(end).some(line => line.trim())) end = -1;
    }
    if (end > start) context = lines.splice(start, end - start).join(newline).trim();
  }
  const script = lines.map(line => {
    const body = line.replace(/^(\s*【(?:剧本)?正文】)\s*(?=\S)/, "$1" + newline);
    return body.length > 160 ? body.replace(/([。！？…」”】])[^\S\r\n]+(?=\S)/g, "$1" + newline) : body;
  }).join(newline).trim();
  return context ? { title, script, context } : { title, script };
}

function scriptLayout(text: string) {
  const newline = text.includes("\r\n") ? "\r\n" : "\n";
  const lines = text.split(/\r\n?|\n/);
  const starts = lines.flatMap((line, index) => heading.test(line.trim()) ? [index] : []);
  // Some standalone scripts introduce their opening scene with a body label only.
  if (!starts.length) {
    const body = lines.findIndex(line => bodyHeading.test(line.trim()));
    if (body > 0 && lines.slice(0, body).some(line =>
      castHeading.test(label(line)) || outlineHeading.test(label(line)),
    )) starts.push(body);
  }
  const prefix = lines.slice(0, starts[0] ?? 0);
  const info = frontMatter(prefix, newline);
  // A bare prelude may contain dialogue. Only move recognizable front matter.
  if (!info.title && !info.cast && !info.outline && !/(?:赛道|总集数|备用名|题材)\s*[:：]/.test(info.notes)) {
    info.notes = "";
    if (starts.length) starts[0] = 0;
  }
  const ranges: Array<[number, number]> = [];
  if (starts.length) {
    starts.forEach((start, i) => ranges.push([start, starts[i + 1] ?? lines.length]));
  } else {
    let start = 0;
    lines.forEach((line, i) => {
      if (line.trim() === "---") {
        ranges.push([start, i]);
        start = i + 1;
      }
    });
    ranges.push([start, lines.length]);
  }
  return {info, lines, newline, ranges};
}

// A synopsis may precede an unlabelled script. Adding a body marker to such
// input would move the original dialogue into the synopsis on the next import.
function isOutlineOnly(lines: string[]) {
  if (!lines.some(line => outlineHeading.test(label(line)))) return false;
  if (lines.some(line => bodyHeading.test(line.trim()) || heading.test(line.trim()))) return false;
  const {outline, notes, cast} = frontMatter(lines, "\n");
  const scene = /^(?:[△▲▽]|(?:场景|场次|地点|时间|出场人物|旁白|画外音)[：:]|\d+\s*[-－.]\s*\d+|(?:内景|外景|日内|夜内|日外|夜外)\s*)/;
  if (lines.some(line => scene.test(line.trim()))) return false;
  const dialogue = /^[^：:，。！？\s]{1,18}\s*[：:]/;
  if (outline.split("\n").some(line => !outlineHeading.test(label(line)) && dialogue.test(line.trim()))) return false;
  if (notes.split("\n").some(line => dialogue.test(line.trim()) &&
    !/^(?:赛道|总集数|类型|备用名|题材|集数|时长|短剧名称|剧本名称|剧名|片名|作者)\s*[:：]/.test(line.trim()))) return false;
  // A repeated character cue after a cast list is likely to be dialogue.
  const names = new Set<string>();
  for (const line of cast.split("\n")) {
    const name = line.trim().match(dialogue)?.[0].slice(0, -1).trim();
    if (name && names.has(name)) return false;
    if (name) names.add(name);
  }
  return true;
}

// Use the original lines here, before extracting cast notes or normalizing long paragraphs.
// Looking up the episode by substring can otherwise replace an earlier identical scene.
export function episodeSource(text: string, index: number) {
  const {lines, newline, ranges} = scriptLayout(text);
  const [start, end] = ranges[index];
  const source = lines.slice(start, end).join("\n");
  return {
    source,
    outlineOnly: ranges.length === 1 && isOutlineOnly(lines),
    replace(candidate: string) {
      return [...lines.slice(0, start), candidate, ...lines.slice(end)].join("\n").replace(/\n/g, newline);
    },
  };
}

export function parseScript(text: string, title: string): ParsedScript {
  const {info, lines, newline, ranges} = scriptLayout(text);
  const name = title.trim() || info.title || "新剧本";
  const parts = ranges.map(([start, end]) => lines.slice(start, end));
  return {
    ...info,
    title: name,
    episodes: parts.map((part, i) => episodeText(part,
      parts.length > 1 ? `${name} · 第 ${i + 1} 集` : name, newline)),
  };
}
