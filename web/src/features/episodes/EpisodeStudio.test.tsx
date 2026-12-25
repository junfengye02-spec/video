import { useState } from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { httpClient } from "../../platform/http/HttpClient";
import { generationService } from "../generation/GenerationService";
import { batches, type Run } from "./episodeBatch";
import { EpisodeStudio } from "./EpisodeStudio";

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

function setup(configured = true, initialScript = "推门。\n---\n回头。") {
  vi.spyOn(generationService, "listModels").mockImplementation(async capability => ({
    capability, models: ["Dreamina Seedance 2.6 flash", "gpt-5.5", "gpt-image-2"],
    profiles: configured ? [{
      model_id: "Dreamina Seedance 2.6 flash", operation: "text_to_video",
      duration_mode: "fixed", fixed_duration_seconds: 10,
    }] : [],
  } as Awaited<ReturnType<typeof generationService.listModels>>));
  vi.spyOn(batches, "list").mockResolvedValue({runs: []});
  const start = vi.spyOn(batches, "start");
  function Editor() {
    const [script, setScript] = useState(initialScript);
    return <EpisodeStudio title="雨夜" script={script} textModel="gpt-5.5"
      onScript={setScript} onTitle={vi.fn()} onTextModel={vi.fn()} onBack={vi.fn()} />;
  }
  render(<Editor />);
  return start;
}

const run: Run = {
  id:"run1", status:"requests", created_at:"2026-01-01", auto:true, video_model:"Dreamina Seedance 2.6 flash",
  budget_units:12000000, spent_units:3000, held_units:0, episodes:[
    {title:"雨夜", stage:"requests", project_id:"pid", plan_id:"plan", completed:0, total:0, task_id:null, error:null},
  ],
};

async function enabledButton(name: string) {
  const button = screen.getByRole("button", {name});
  await waitFor(() => expect(button).toBeEnabled());
  return button;
}

it("keeps retry identity, previews the exact plan, then explicitly releases the video queue", async () => {
  const start = setup().mockRejectedValueOnce(new Error("网络中断")).mockResolvedValue(run);
  const control = vi.spyOn(batches,"control").mockResolvedValue({...run,status:"running"});
  const read = vi.spyOn(httpClient,"json").mockResolvedValue({requests:[
    {unit_id:"u", seconds:4, operation:"image_to_video", status:"ready", images:[
      {image_index:1, role:"character", label:"林岚", media_url:"/api/projects/pid/media/assets/images/actor.png",sha256:"abc"},
      {image_index:2, role:"start_frame", asset_id:null},
    ], prompt:"雨中推门"},
  ]});
  expect(screen.getByText("已识别 2 集")).toBeVisible();
  fireEvent.click(screen.getByRole("button",{name:"单集时长"}));
  fireEvent.click(screen.getByRole("menuitem",{name:"严格时长"}));
  fireEvent.click(screen.getByText("分阶段审核"));
  fireEvent.click(screen.getByLabelText("生成视频前让我确认"));
  fireEvent.click(screen.getByLabelText("先看分镜和资产清单"));
  fireEvent.click(await enabledButton("准备视频 · 2 集"));
  expect(start).not.toHaveBeenCalled();
  const confirm = await enabledButton("确认并准备 2 集");
  fireEvent.click(confirm);
  await screen.findByText("网络中断");
  fireEvent.click(confirm);
  fireEvent.click(await screen.findByText("雨夜"));
  fireEvent.click(await screen.findByText("查看请求与附件"));
  await screen.findByText("雨中推门");
  expect(screen.getByAltText("角色 · 林岚")).toHaveAttribute("src","/api/projects/pid/media/assets/images/actor.png?v=abc");
  expect(screen.getByText(/图 2 · 首帧 · 等待前序尾帧/)).toBeInTheDocument();
  expect(start).toHaveBeenCalledTimes(2);
  expect(start.mock.calls[0]).toEqual(start.mock.calls[1]);
  expect(start).toHaveBeenCalledWith(expect.objectContaining({
    concurrency:2, review_requests:true, duration_policy:"strict",
    duration_seconds:30, allow_longer:false, idempotency_key:expect.any(String),
  }));
  expect(read).toHaveBeenCalledWith("/api/projects/pid/generation-plan/plan/requests",{method:"GET"});
  expect(control).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button",{name:"核对 1 集视频"}));
  expect(control).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("确认并生成这 1 集视频"));
  await screen.findByText("暂停制作");
  expect(control).toHaveBeenCalledWith("run1","confirm",["plan"]);
});

it("does not transfer an approval for a proposal to video generation", async () => {
  const start = setup();
  fireEvent.click(screen.getByText("分阶段审核"));
  fireEvent.click(await enabledButton("生成方案 · 2 集"));
  expect(screen.getByText("确认生成方案 · 2 集")).toBeVisible();
  fireEvent.click(screen.getByText("返回修改"));
  fireEvent.click(screen.getByText("自动成片"));
  fireEvent.click(await enabledButton("一键成片 · 2 集"));
  expect(screen.getByText("确认并生成 2 集")).toBeVisible();
  expect(start).not.toHaveBeenCalled();
});

it("prevents an automatic purchase when video duration is unconfigured", async () => {
  const start = setup(false);
  await screen.findByText(/请在高级设置中选择/);
  expect(screen.getByRole("button",{name:"一键成片 · 2 集"})).toBeDisabled();
  expect(start).not.toHaveBeenCalled();
});

it("keeps the entire script when making only the first episode, with no spending cap", async () => {
  const start=setup().mockResolvedValue(run);
  expect(screen.queryByRole("spinbutton",{name:/预算/})).toBeNull();
  fireEvent.click(screen.getByText(/制作范围/));
  fireEvent.click(screen.getByText("仅首集"));
  fireEvent.click(await enabledButton("一键成片"));
  expect(start).not.toHaveBeenCalled();
  fireEvent.click(await enabledButton("确认并生成 1 集"));
  await screen.findByText("雨夜");
  expect(start.mock.calls[0][0]).not.toHaveProperty("budget_units");
  expect(start).toHaveBeenCalledWith(expect.objectContaining({
    auto:true, allow_longer:true, references:true, review_requests:false, duration_policy:"director",
    project_title:"雨夜", concurrency:2,
    episodes:[
      {title:"雨夜 · 第 1 集",script:"推门。",selected:true},
      {title:"雨夜 · 第 2 集",script:"回头。",selected:false},
    ],
  }));
});

it("keeps single scripts free of episode controls, including the confirmation and submitted scope", async () => {
  const start = setup(true, "").mockResolvedValue(run);
  const input = screen.getByLabelText("剧本内容");
  fireEvent.blur(input);
  expect(input).toHaveAttribute("aria-invalid", "false");
  expect(screen.queryByText(/多集批量|制作范围|已识别|第 1 集|单集|同时制作上限/)).toBeNull();
  fireEvent.change(input, {target: {value:"推门。"}});
  expect(screen.getByRole("button", {name:"成片时长"})).toBeVisible();
  fireEvent.click(await enabledButton("一键成片"));
  expect(screen.queryByText(/制作范围|1 集/)).toBeNull();
  fireEvent.click(await enabledButton("确认生成"));
  await waitFor(() => expect(start).toHaveBeenCalledWith(expect.objectContaining({
    concurrency:1, episodes:[{title:"雨夜", script:"推门。", selected:true}],
  })));
});

it("detects pasted headings, keeps the selection during edits and resets it after merging episodes", async () => {
  setup(true, "");
  const input = screen.getByLabelText("剧本内容");
  const edit = (value: string) => fireEvent.change(input, {target:{value}});
  edit("第一集 夜雨\n推门。\n第2集 清晨\n回头。");
  expect(screen.getByText("已识别 2 集")).toBeVisible();
  fireEvent.click(screen.getByText(/制作范围/));
  fireEvent.click(screen.getByText("仅首集"));
  edit("第一集 夜雨\n推门。\n第2集 清晨\n回过头。");
  expect(screen.getByLabelText("第 2 集")).not.toBeChecked();
  edit("推门。回过头。");
  expect(screen.queryByText(/制作范围|已识别/)).toBeNull();
  edit("推门。\n---\n回过头。");
  expect(await enabledButton("一键成片 · 2 集")).toBeVisible();
});

it("applies automatic detection to imported scripts", async () => {
  setup(true, "");
  const file = {name:"雨夜.md", text:async () => "## 第1集 雨\r\n推门。\r\n## 第二集 晴\r\n回头。"};
  fireEvent.change(screen.getByLabelText("导入剧本"), {target:{files:[file]}});
  expect(await screen.findByText("已识别 2 集")).toBeVisible();
  expect(await enabledButton("一键成片 · 2 集")).toBeVisible();
});

it("separates script notes from the body and confirms the site cleanup default", async () => {
  vi.spyOn(httpClient, "json").mockResolvedValue({ enabled: true, model: "gpt-5.5" });
  const start = setup(true, "人物小传\n甲：演员\n剧情大纲\n寻找真相\n第1集\n甲：开门。").mockRejectedValue(new Error("停止"));
  await waitFor(() => expect(screen.getByLabelText("AI 剧本清洗")).toBeChecked());
  expect(start).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("分阶段审核"));
  fireEvent.click(await enabledButton("生成方案"));
  expect(screen.getByRole("dialog")).toHaveTextContent("按集标注场景和对白");
  fireEvent.click(await enabledButton("确认生成方案"));
  await waitFor(() => expect(start).toHaveBeenCalledWith(expect.objectContaining({
    cleanup_model: "gpt-5.5", script_info: { cast: "人物小传\n甲：演员", outline: "剧情大纲\n寻找真相", notes: "" },
    episodes: [{ title: "雨夜", script: "第1集\n甲：开门。", selected: true }],
  })));
});

it("lets the creator opt out of the enabled GPT cleanup default for a single project", async () => {
  vi.spyOn(httpClient, "json").mockResolvedValue({ enabled: true, model: "gpt-6.3-astra" });
  const start = setup(true, "雨夜。").mockRejectedValue(new Error("停止"));
  const toggle = screen.getByLabelText("AI 剧本清洗");
  await waitFor(() => expect(toggle).toBeChecked());
  fireEvent.click(toggle);
  fireEvent.click(screen.getByText("分阶段审核"));
  fireEvent.click(await enabledButton("生成方案"));
  expect(screen.getByRole("dialog")).not.toHaveTextContent("按集标注场景和对白");
  fireEvent.click(await enabledButton("确认生成方案"));
  expect(start).toHaveBeenCalledTimes(1);
  expect(start.mock.calls[0][0]).not.toHaveProperty("cleanup_model");
});
