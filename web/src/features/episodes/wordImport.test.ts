import { strToU8, zipSync } from "fflate";
import { describe, expect, it, vi } from "vitest";
import { readWordScript } from "./wordImport";

const namespace = "http://schemas.openxmlformats.org/wordprocessingml/2006/main";

function word(body: string, prefix = "") {
  const xml = `${prefix}<w:document xmlns:w="${namespace}"><w:body>${body}</w:body></w:document>`;
  const archive = zipSync({
    "word/document.xml": strToU8(xml),
    "word/_rels/document.xml.rels": strToU8('<Relationship Target="https://example.org" TargetMode="External"/>'),
    "word/header1.xml": strToU8("<w:t>忽略页眉</w:t>"),
  });
  return new File([archive.buffer as ArrayBuffer], "剧本.DOCX");
}

describe("Word 剧本导入", () => {
  it("按正文顺序拼接文字、段落、表格与手动换行，只读取本地文本", async () => {
    const fetch = vi.spyOn(globalThis, "fetch");
    try {
      const file = word(`
        <w:p><w:r><w:t> 第</w:t></w:r><w:r><w:t>一集 </w:t></w:r></w:p>
        <w:p/><w:del><w:p><w:r><w:t>已删除</w:t></w:r></w:p></w:del>
        <w:tbl><w:tr>
          <w:tc><w:p><w:r><w:t>室内</w:t><w:tab/><w:t>日</w:t></w:r></w:p></w:tc>
          <w:tc><w:p><w:r><w:t>甲&amp;乙</w:t><w:br/><w:t>对白</w:t><w:cr/><w:t>旁白</w:t></w:r></w:p></w:tc>
        </w:tr></w:tbl>
        <w:p><w:hyperlink><w:r><w:t>尾声</w:t></w:r></w:hyperlink></w:p>`);
      expect(await readWordScript(file)).toBe("第一集\n室内\t日\n甲&乙\n对白\n旁白\n尾声");
      expect(fetch).not.toHaveBeenCalled();
    } finally {
      fetch.mockRestore();
    }
  });

  it("提示旧版 Word 转换为 docx", async () => {
    await expect(readWordScript(new File([], "旧稿.DOC"))).rejects.toThrow(/另存为.*\.docx/);
  });

  it("拒绝损坏、空白或声明外部实体的正文", async () => {
    await expect(readWordScript(new File(["坏文件"], "稿.docx"))).rejects.toThrow(/无法读取/);
    await expect(readWordScript(word("<w:p>"))).rejects.toThrow(/无法读取/);
    await expect(readWordScript(word("<w:p/>"))).rejects.toThrow(/正文/);
    await expect(readWordScript(word("<w:t><w:t>错误嵌套</w:t></w:t>"))).rejects.toThrow(/无法读取/);
    const file = word("<w:p/>", '<!DOCTYPE x [<!ENTITY external SYSTEM "file:///tmp/test">]>');
    await expect(readWordScript(file)).rejects.toThrow(/无法读取/);
  });

  it("限制文件大小及正文解压大小", async () => {
    const large = word("");
    Object.defineProperty(large, "size", { value: 50 * 1024 * 1024 });
    await expect(readWordScript(large)).rejects.toThrow(/过大/);
    await expect(readWordScript(word("a".repeat(8 * 1024 * 1024)))).rejects.toThrow(/过大/);
    await expect(readWordScript(word("<w:p/>".repeat(300_000)))).rejects.toThrow(/过大/);
  });
});
