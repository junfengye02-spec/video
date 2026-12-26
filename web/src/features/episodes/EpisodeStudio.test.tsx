import { useState } from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { httpClient } from "../../platform/http/HttpClient";
import { generationService } from "../generation/GenerationService";
import { batches, type Run } from "./episodeBatch";
import { EpisodeStudio } from "./EpisodeStudio";
import { defaultsKey } from "./modelDefaults";

afterEach(() => { cleanup(); vi.restoreAllMocks(); localStorage.removeItem(defaultsKey); });

function setup(configured = true, initialScript = "推门。\n---\n回头。") {
  if (!vi.isMockFunction(httpClient.json)) {
    vi.spyOn(httpClient, "json").mockResolvedValue({enabled:false, model:"gpt-6.3-astra"});
  }
  const profile = {
    provider: "newapi", operation: "text_to_video" as const, supported_duration_seconds: [],
    supports_start_frame: false, supports_end_frame: false, supports_extend: false,
    supports_multi_shot_prompt: true, max_narrative_beats_per_unit: null,
    contract_source: "provider_catalog" as const, profile_revision: "test",
    duration_configuration_status: "configured" as const,
  };
  vi.spyOn(generationService, "listModels").mockImplementation(async capability => ({
    capability, models: capability === "video" ? ["Muse 2 Video", "muse-video-2.0", "Dreamina Seedance 2.6 flash", "lumen-h3-30s-stitch"] : ["gpt-5.5", "gpt-image-2"],
    profiles: configured && capability === "video" ? [{
      ...profile, model_id: "muse-video-2.0", fixed_duration_seconds: null,
      duration_mode: "flexible", min_duration_seconds: 4, max_duration_seconds: 15, step_duration_seconds: 1,
    }, {
      ...profile, model_id: "Dreamina Seedance 2.6 flash", min_duration_seconds: null, max_duration_seconds: null,
      duration_mode: "fixed", fixed_duration_seconds: 10,
    }, {
      ...profile, model_id: "lumen-h3-30s-stitch", min_duration_seconds: null, max_duration_seconds: null,
      duration_mode: "fixed", fixed_duration_seconds: 16,
    }] : [],
  }));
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
  id:"run1", status:"requests", created_at:"2026-01-01", auto:true, video_model:"muse-video-2.0",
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
    video_model:"muse-video-2.0", duration_seconds:30, allow_longer:false, idempotency_key:expect.any(String),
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

it("distinguishes the episode length from the exact default model’s per-call range", async () => {
  setup();
  expect(await screen.findByText(/单次生成 4–15 秒，按内容时长向上取整到秒/)).toBeVisible();
  fireEvent.click(screen.getByText("高级设置"));
  expect(screen.getByRole("button", {name: "分镜视频"})).toHaveTextContent("muse-video-2.0 · 单次 4–15 秒，每档 1 秒");
});

it("keeps an explicit saved video model and its own duration", async () => {
  localStorage.setItem(defaultsKey, JSON.stringify({video: "Dreamina Seedance 2.6 flash"}));
  const start = setup().mockResolvedValue(run);
  fireEvent.click(screen.getByText("高级设置"));
  expect(await screen.findByRole("button", {name: "分镜视频"})).toHaveTextContent("Dreamina Seedance 2.6 flash");
  expect(screen.queryByText(/单次生成 4–15 秒/)).toBeNull();
  fireEvent.click(await enabledButton("一键成片 · 2 集"));
  fireEvent.click(await enabledButton("确认并生成 2 集"));
  expect(start).toHaveBeenCalledWith(expect.objectContaining({video_model: "Dreamina Seedance 2.6 flash"}));
});

it("shows the 16 second request duration without replacing the Lumen model or starting a job", async () => {
  localStorage.setItem(defaultsKey, JSON.stringify({video: "lumen-h3-30s-stitch"}));
  const start = setup();
  fireEvent.click(screen.getByText("高级设置"));
  expect(await screen.findByText(/每个视频单元固定请求 16 秒/)).toBeVisible();
  expect(screen.getByRole("button", {name: "分镜视频"})).toHaveTextContent("lumen-h3-30s-stitch");
  expect(start).not.toHaveBeenCalled();
});

it("检查有缺口的一集，采用后才更新对应正文", async () => {
  const original = "人物小传\n小羽：警官\n第一集\n门开了。\n第二集\n【待补】";
  const start = setup(true, original);
  const check = vi.mocked(httpClient.json).mockResolvedValue({
    candidate: "第二集\n她退后一步。",
    findings: [{line: 2, reason: "缺动作", addition: "她退后一步。"}],
  });
  expect(check).not.toHaveBeenCalledWith("/api/script-completion/preview", expect.anything());
  fireEvent.click(screen.getByText(/剧本检查与补全 · 1 集需核对/));
  fireEvent.click(await enabledButton("检查并给出建议"));
  const apply = await screen.findByRole("button", {name: "采用本集草稿"});
  expect(check).toHaveBeenCalledWith("/api/script-completion/preview", {
    method: "POST", body: expect.objectContaining({
      script: "第二集\n【待补】", cast: "人物小传\n小羽：警官", episode: 2,
      model: "gpt-5.5", outline_only: false, idempotency_key: expect.any(String),
    }),
  });
  expect(screen.getByLabelText("剧本内容")).toHaveValue(original);
  fireEvent.click(apply);
  expect(screen.getByLabelText("剧本内容")).toHaveValue(original.replace("【待补】", "她退后一步。"));
  expect(screen.queryByText("采用本集草稿")).not.toBeInTheDocument();
  expect(start).not.toHaveBeenCalled();
});

it("从大纲起草的建议可以放弃，修改原文会使旧草稿失效", async () => {
  const original = "【剧情大纲】\n她回到了家。";
  const start = setup(true, original);
  vi.mocked(httpClient.json).mockResolvedValue({
    candidate: original + "\n【剧本正文】\n她推开门。",
    findings: [{line: 2, reason: "缺少正文", addition: "她推开门。"}],
  });
  fireEvent.click(screen.getByText(/剧本检查与补全/));
  fireEvent.click(await enabledButton("起草本集正文"));
  fireEvent.click(await screen.findByRole("button", {name: "保留原文"}));
  expect(screen.getByLabelText("剧本内容")).toHaveValue(original);
  fireEvent.click(await enabledButton("起草本集正文"));
  await screen.findByRole("button", {name: "采用本集草稿"});
  fireEvent.change(screen.getByLabelText("剧本内容"), { target: { value: original + "她敲门。" } });
  expect(screen.queryByText("采用本集草稿")).not.toBeInTheDocument();
  expect(screen.getByText("原文已变更，请重新检查。")).toBeVisible();
  expect(start).not.toHaveBeenCalled();
});

it("拒绝把补全内容写到分集人物资料里", async () => {
  const original = "第二集\n【本集人物】\n小羽：警官\n【正文】\n待补";
  setup(true, original);
  const request = vi.mocked(httpClient.json).mockResolvedValue({
    candidate: original.replace("小羽：警官", "小羽：警官\n新增人物"),
    findings: [{line: 3, reason: "缺失", addition: "新增人物"}],
  });
  fireEvent.click(screen.getByText(/剧本检查与补全/));
  fireEvent.click(await enabledButton("检查并给出建议"));
  expect(await screen.findByRole("button", {name: "采用本集草稿"})).toBeDisabled();
  expect(request).toHaveBeenCalledWith("/api/script-completion/preview", {
    method: "POST", body: expect.objectContaining({ first_body_line: 4, max_added_chars: 9989 }),
  });
  expect(screen.getByLabelText("剧本内容")).toHaveValue(original);
});
