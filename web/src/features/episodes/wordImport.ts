import { unzipSync } from "fflate";

const documentPath = "word/document.xml";
const maxFileSize = 24 * 1024 * 1024;
const maxDocumentSize = 8 * 1024 * 1024;
const invalid = "无法读取 Word 文档，请检查文件是否损坏或已加密，再另存为 .docx。";
const tooLarge = "Word 正文过大，请分卷后导入。";

function readBytes(file: File): Promise<Uint8Array> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error(invalid));
    reader.onload = () => resolve(new Uint8Array(reader.result as ArrayBuffer));
    reader.readAsArrayBuffer(file);
  });
}

function documentXml(bytes: Uint8Array): string {
  let entries = 0;
  let expectedSize: number | undefined;
  try {
    // Check the ZIP directory before fflate allocates the output. Never inflate media or relationships.
    const files = unzipSync(bytes, {
      filter({ name, size, originalSize }) {
        if (++entries > 4096) throw new Error(tooLarge);
        if (name !== documentPath) return false;
        if (expectedSize !== undefined) throw new Error(invalid);
        if (size > maxDocumentSize || originalSize > maxDocumentSize) throw new Error(tooLarge);
        expectedSize = originalSize;
        return true;
      },
    });
    const xml = files[documentPath];
    if (!xml || xml.length !== expectedSize) throw new Error(invalid);
    return new TextDecoder("utf-8", { fatal: true }).decode(xml);
  } catch (error) {
    if (error instanceof Error && error.message === tooLarge) throw error;
    throw new Error(invalid);
  }
}

export async function readWordScript(file: File): Promise<string> {
  if (/\.doc$/i.test(file.name)) throw new Error("旧版 .doc 文件请先用 Word 或 WPS 另存为 .docx 后导入。");
  if (!/\.docx$/i.test(file.name)) throw new Error("请选择 .docx 格式的 Word 文档。");
  if (file.size > maxFileSize) throw new Error("Word 文件过大，请移除图片或分卷至 24 MB 以内。");

  const xml = documentXml(await readBytes(file));
  if (/<!DOCTYPE|<!ENTITY/i.test(xml)) throw new Error(invalid);
  // Also bound DOM size for highly repetitive XML with many tiny elements.
  let tags = 0;
  for (let i = xml.indexOf("<"); i !== -1; i = xml.indexOf("<", i + 1)) {
    if (++tags > 300_000) throw new Error(tooLarge);
  }
  const doc = new DOMParser().parseFromString(xml, "application/xml");
  const ns = doc.documentElement.namespaceURI;
  if (doc.documentElement.localName !== "document" ||
      (ns !== "http://schemas.openxmlformats.org/wordprocessingml/2006/main" &&
       ns !== "http://purl.oclc.org/ooxml/wordprocessingml/main")) throw new Error(invalid);
  const body = doc.getElementsByTagNameNS(ns, "body")[0];
  if (!body) throw new Error(invalid);

  // Table cells contain ordinary paragraphs. Walk them once, in document order.
  const walker = doc.createTreeWalker(body, NodeFilter.SHOW_ELEMENT, {
    acceptNode(node) {
      const element = node as Element;
      if (element.namespaceURI !== ns) return NodeFilter.FILTER_SKIP;
      if (element.localName === "del" || element.localName === "moveFrom") return NodeFilter.FILTER_REJECT;
      return NodeFilter.FILTER_ACCEPT;
    },
  });
  const text: string[] = [];
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    switch ((node as Element).localName) {
      case "p":
      case "br":
      case "cr":
        text.push("\n");
        break;
      case "tab":
        text.push("\t");
        break;
      case "t":
        if ((node as Element).childElementCount) throw new Error(invalid);
        text.push(node.textContent ?? "");
    }
  }
  const script = text.join("").split(/[\r\n\u2028\u2029]/).map(line => line.trim()).filter(Boolean).join("\n");
  if (!script) throw new Error("未找到可导入的 Word 正文，请确认文档包含可选取的文字。");
  return script;
}
