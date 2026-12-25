import { describe, expect, it } from "vitest";
import { parseScript } from "./scriptImport";

describe("parseScript", () => {
  it("以集标题为准，卷首资料里的分隔线不切集", () => {
    const text = [
      "短剧名称：《灯塔》 2集", "500字主线", "灯塔重燃。", "二、人物小传及全剧服装配饰清单",
      "【主角】", "小禾：守塔人", "---", "【配角】", "老胡：船长",
      "第 1 集", "1-1 日外 港口", "人物：小禾", "小禾：第二集？", "第 2 集", "灯亮了。",
    ].join("\n");
    const parsed = parseScript(text, "");
    expect(parsed.title).toBe("灯塔");
    expect(parsed.notes).toBe("短剧名称：《灯塔》 2集");
    expect(parsed.outline).toBe("500字主线\n灯塔重燃。");
    expect(parsed.cast).toContain("小禾：守塔人\n---\n【配角】\n老胡：船长");
    expect(parsed.episodes).toEqual([
      { title: "灯塔 · 第 1 集", script: "第 1 集\n1-1 日外 港口\n人物：小禾\n小禾：第二集？" },
      { title: "灯塔 · 第 2 集", script: "第 2 集\n灯亮了。" },
    ]);
  });

  it("提取剧级角色和故事梗概，保留原始集标题和同一行的正文", () => {
    const text = "女频《故乡》\n赛道：年代\n【人物清单】\n小禾\n设定：守塔人\n【故事梗概】\n离家。\n第一集《归来》\n【出场人物及背景】\n小禾：18岁。\n另有过路人。\n【剧本正文】 场景：港口\n小禾：我回来了。";
    const result = parseScript(text, "自定义");
    expect(result.title).toBe("自定义");
    expect(result.cast).toBe("【人物清单】\n小禾\n设定：守塔人");
    expect(result.outline).toBe("【故事梗概】\n离家。");
    expect(result.notes).toBe("女频《故乡》\n赛道：年代");
    expect(result.episodes[0].context).toBe("【出场人物及背景】\n小禾：18岁。\n另有过路人。");
    expect(result.episodes[0].script).toBe("第一集《归来》\n【剧本正文】\n场景：港口\n小禾：我回来了。");
  });

  it("无正文标签时只取开头的人物介绍，按句间空白拆开长段", () => {
    const action = "门被推开。 ".repeat(38);
    const text = "第1集 开门\n出场人物\n甲：守塔人\n乙：船长\n" + action + "甲：你说“雨停了？” 乙：没有。\n第2集\n出场人物\n甲：守塔人\n场景：海边\n甲：回来！";
    const [a, b] = parseScript(text, "灯").episodes;
    expect(a.context).toBe("出场人物\n甲：守塔人\n乙：船长");
    expect(a.script).toContain("门被推开。\n甲：你说“雨停了？”\n乙：没有。");
    expect(b.context).toBe("出场人物\n甲：守塔人");
    expect(b.script).toBe("第2集\n场景：海边\n甲：回来！");
  });

  it("没有可辨认的正文边界时保留疑似台词，单集不误切", () => {
    const text = "出场人物\n甲：你来啦。\n乙：我不走了。";
    expect(parseScript(text, "").episodes).toEqual([{ title: "新剧本", script: text }]);
  });
  it("没有集号但有清晰正文标签时仍提取单集的卷首设定", () => {
    const result = parseScript("人物小传\n甲：司机\n---\n乙：医生\n剧情大纲\n突遇大雨。\n【剧本正文】甲：下雨了。", "");
    expect(result.title).toBe("新剧本");
    expect(result.cast).toBe("人物小传\n甲：司机\n---\n乙：医生");
    expect(result.outline).toBe("剧情大纲\n突遇大雨。");
    expect(result.episodes).toEqual([{ title: "新剧本", script: "【剧本正文】\n甲：下雨了。" }]);
  });
});
