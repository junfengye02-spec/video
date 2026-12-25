import { describe, expect, it } from "vitest";
import { parseEpisodes } from "./episodeBatch";

describe("整剧导入", () => {
  it("保留对白和分集标题，识别独立行的中文集号", () => {
    expect(parseEpisodes("第一集 雨夜\n他问：“第二集？”\n第2集\n灯灭。", "剧")).toEqual([
      { title: "剧 · 第 1 集", script: "第一集 雨夜\n他问：“第二集？”" },
      { title: "剧 · 第 2 集", script: "第2集\n灯灭。" },
    ]);
  });
  it("无集标题时按显式分隔符切分，不丢弃空集", () => {
    expect(parseEpisodes("甲\n---\n\n---\n乙", "").map(x => x.script)).toEqual(["甲", "", "乙"]);
  });
  it("单个标题和对白中的集号保留在同一份剧本中", () => {
    const script = "第 1 集：归来\n她问：第二集呢？";
    expect(parseEpisodes(script, "归来")).toEqual([{title:"归来", script}]);
  });
  it("识别 Markdown 标题、全角空格和换行符", () => {
    const script = "片名\r\n## 第　一　集《雨》\r\n下雨了。\r\n## 第2集：晴\r\n天晴了。";
    expect(parseEpisodes(script, "").map(ep => ep.script)).toEqual([
      "片名\r\n## 第　一　集《雨》\r\n下雨了。", "## 第2集：晴\r\n天晴了。",
    ]);
  });
  it("保留每集人物背景，忽略卷首资料里的分隔符", () => {
    const script = "《归来》\n人物小传\n甲：司机\n---\n乙：医生\n第一集\n出场人物\n甲：司机\n下雨。\n第二集\n乙：停车！";
    expect(parseEpisodes(script, "")).toEqual([
      { title: "归来 · 第 1 集", context: "出场人物\n甲：司机", script: "第一集\n下雨。" },
      { title: "归来 · 第 2 集", script: "第二集\n乙：停车！" },
    ]);
  });
});
