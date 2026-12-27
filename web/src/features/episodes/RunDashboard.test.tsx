import { httpClient } from "../../platform/http/HttpClient";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Run } from "./episodeBatch";
import { RunDashboard } from "./RunDashboard";

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it.each([
  ["complete", "已采用 AI 清洗标注"],
  ["fallback", "AI 清洗未成功，已按规则继续"],
  ["pending", "规划时 AI 清洗待对账，已按规则继续"],
  ["awaiting_payment", "AI 清洗未完成支付，已按规则继续"],
  [undefined, ""],
] as const)("shows the episode's cleanup outcome %s without changing review status", (status, label) => {
  const run: Run = {
    id: "run", status: "review", created_at: "2026-01-01", auto: false, video_model: "model",
    budget_units: null, spent_units: 3000, held_units: 0,
    episodes: [{
      title: "夜车", stage: "review", project_id: "pid", completed: 0, total: 0,
      task_id: null, error: null, cleanup_status: status,
    }],
  };
  render(<RunDashboard id={run.id} initial={run} />);
  fireEvent.click(screen.getByRole("button", { name: /夜车/ }));
  if (label) expect(screen.getByText(label)).toBeVisible();
  else expect(screen.queryByText(/AI 清洗/)).toBeNull();
});

function videoRun(episode: Partial<Run["episodes"][number]>): Run {
  return {
    id: "r", status: "running", created_at: "2026-01-01", auto: true, video_model: "model",
    budget_units: null, spent_units: 0, held_units: 0,
    episodes: [{
      title: "夜车", stage: "videos", project_id: "pid", completed: 0, total: 1,
      task_id: "task", task_status: "waiting_provider", error: null, ...episode,
    }],
  };
}

it("keeps completed counts while showing actual provider progress before expansion", () => {
  const initial = videoRun({provider_progress: [{position: 0, progress: 40}]});
  render(<RunDashboard id={initial.id} initial={initial} />);
  const row = screen.getByRole("button", {name: /夜车/});
  expect(row).toHaveTextContent("供应商 40%");
  expect(row).toHaveTextContent("0/1");
  expect(screen.getByText(/已完成 0 \/ 1 集/)).toBeVisible();
});

it.each([["videos", "等待供应商"], ["rendering", "合成中"]])("does not invent progress in %s", (stage, label) => {
  const initial = videoRun({stage, task_status: stage === "videos" ? "waiting_provider" : "running"});
  render(<RunDashboard id={initial.id} initial={initial} />);
  const row = screen.getByRole("button", {name: /夜车/});
  expect(row).toHaveTextContent(label);
  expect(row).not.toHaveTextContent("%");
});

it("keeps concurrent provider readings distinct from finished units", () => {
  const initial = videoRun({completed: 1, total: 3, provider_progress: [
    {position: 1, progress: 40}, {position: 2, progress: 80},
  ]});
  render(<RunDashboard id={initial.id} initial={initial} />);
  const row = screen.getByRole("button", {name: /夜车/});
  expect(row).toHaveTextContent("1/3");
  fireEvent.click(row);
  expect(screen.getByText(/单元 2.*40%/)).toBeVisible();
  expect(screen.getByText(/单元 3.*80%/)).toBeVisible();
});

it("rechecks one unconfirmed episode once without re-submitting video and adopts the full run", async () => {
  const initial = videoRun({project_id:"p/1", completed:1, total:2, provider_wait:"unconfirmed",
    provider_wait_seconds:125, provider_progress:[{position:1,progress:40}]});
  initial.status = "attention";
  const post = vi.spyOn(httpClient, "json").mockResolvedValue(videoRun({stage:"rendering",task_status:"running"}));
  render(<RunDashboard id={initial.id} initial={initial} />);
  const row = screen.getByRole("button", { name:/夜车/ });
  expect(row).toHaveTextContent("未确认生成结果");
  expect(row).toHaveTextContent("1/2");
  expect(screen.queryByText(/修复后继续|重试失败单元/)).toBeNull();
  fireEvent.click(row);
  expect(screen.getByText(/已等待 2 分 5 秒/)).toBeVisible();
  expect(screen.getByText(/不会重新生成/)).toBeVisible();
  const button = screen.getByRole("button", {name:"重新查询"});
  fireEvent.click(button);
  expect(button).toBeDisabled();
  fireEvent.click(button);
  expect(post).toHaveBeenCalledTimes(1);
  expect(post).toHaveBeenCalledWith("/api/episode-runs/r/episodes/p%2F1/recheck", {method:"POST"});
  await screen.findByText("合成中");
  expect(screen.getByText("暂停制作")).toBeVisible();
  expect(screen.queryByText("重新查询")).toBeNull();
});

it("distinguishes a provider check from failure, even when the last reported progress is available", () => {
  const initial = videoRun({provider_wait:"checking", provider_progress:[{position:0,progress:50}]});
  render(<RunDashboard id={initial.id} initial={initial} />);
  const row = screen.getByRole("button", {name:/夜车/});
  expect(row).toHaveTextContent("核对中");
  fireEvent.click(row);
  expect(screen.getByText(/单元 1.*50%/)).toBeVisible();
  expect(screen.queryByText(/等待供应商|重试失败单元|重新查询/)).toBeNull();
});

it.each(["running", "paused", "attention"])("only retries a confirmed failure for the affected episode, current status %s", async status => {
  const initial = videoRun({task_status:"failed", retryable_video:true, video_retry_key:"key-1", error:"生成失败"});
  initial.status = status;
  const control = vi.spyOn(httpClient, "json").mockResolvedValue(videoRun({}));
  render(<RunDashboard id={initial.id} initial={initial} />);
  fireEvent.click(screen.getByRole("button", {name:/夜车/}));
  if (status === "paused") {
    expect(screen.getByText(/先恢复制作/)).toBeVisible();
    expect(screen.queryByText("重试失败单元并继续成片")).toBeNull();
    return;
  }
  const button = screen.getByRole("button", {name:"重试失败单元并继续成片"});
  fireEvent.click(button);
  expect(control).not.toHaveBeenCalled();
  const retry = screen.getByRole("button", {name:"确认重试本集"});
  fireEvent.click(retry);
  fireEvent.click(retry);
  expect(control).toHaveBeenCalledTimes(1);
  expect(control).toHaveBeenCalledWith("/api/episode-runs/r/episodes/pid/retry-video", {method:"POST",body:{retry_key:"key-1"}});
  await screen.findByText("等待供应商");
});

it("does not offer video retry for a non-retryable failure", () => {
  const initial = videoRun({task_status:"failed", error:"生成失败", retryable_video:false});
  initial.status = "attention";
  render(<RunDashboard id={initial.id} initial={initial} />);
  fireEvent.click(screen.getByRole("button", {name:/夜车/}));
  expect(screen.queryByText("重试失败单元并继续成片")).toBeNull();
});

it.each([
  {error:"视频失败", retryable_video:true},
  {error:null, retryable_video:true, video_retry_key:"k"},
  {error:"原任务尚待核对", provider_wait:"unconfirmed" as const, retryable_video:true, video_retry_key:"k"},
])("requires a confirmed error and retry key, with no unresolved query: %o", episode => {
  const initial = videoRun(episode);
  initial.status = "attention";
  render(<RunDashboard id={initial.id} initial={initial} />);
  fireEvent.click(screen.getByRole("button", {name:/夜车/}));
  expect(screen.queryByRole("button", {name:"重试失败单元并继续成片"})).toBeNull();
});

it("leaves an unconfirmed episode available for manual lookup after an error", async () => {
  const initial = videoRun({provider_wait:"unconfirmed"});
  const post = vi.spyOn(httpClient, "json").mockRejectedValue(new Error("暂时无法查询"));
  render(<RunDashboard id={initial.id} initial={initial} />);
  fireEvent.click(screen.getByRole("button", {name:/夜车/}));
  const button = screen.getByRole("button", {name:"重新查询"});
  fireEvent.click(button);
  await screen.findByText("暂时无法查询");
  expect(button).toBeEnabled();
  expect(screen.getByText("未确认生成结果")).toBeVisible();
  expect(post).toHaveBeenCalledTimes(1);
});

it.each(["running", "attention"])("starts only the 49 remaining episodes while the first is %s", async status => {
  const initial = videoRun({stage: "planning", error: status === "attention" ? "规划失败" : null});
  initial.status = status;
  const positions = Array.from({length: 49}, (_, i) => i + 1);
  for (const i of positions) initial.episodes.push({
    title: "分集" + i, stage: "draft", project_id: null, completed: 0, total: 0, task_id: null, error: null,
  });
  const send = vi.spyOn(httpClient, "json").mockResolvedValue(initial);
  render(<RunDashboard id="r" initial={initial} />);
  expect(screen.getByText(/已完成 0 \/ 1 集.*待制作 49 集/)).toBeVisible();
  expect(screen.queryByText("一键成片 · 剩余 49 集")).toBeNull();
  fireEvent.click(screen.getByRole("button", {name: "选择待制作集数 · 49 集"}));
  expect(screen.getByText(/已选 0 \/ 49/)).toBeVisible();
  fireEvent.click(screen.getByRole("button", {name: "全选"}));
  fireEvent.click(screen.getByRole("button", {name: "开始生成这 49 集"}));
  expect(send).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", {name: "确认开始制作"}));
  expect(send).toHaveBeenCalledTimes(1);
  expect(send).toHaveBeenCalledWith("/api/episode-runs/r/episodes/start?append=true", {method:"POST", body:{positions}});
  await screen.findByText(/已加入 49 集/);
});

it("offers single-episode start and keeps director recovery separate from starting more episodes", async () => {
  const initial = videoRun({stage:"planning", task_status:"failed", error:"规划失败", plan_retry_key:"original"});
  initial.status = "attention";
  initial.episodes.push({title:"后续故事", stage:"draft", project_id:null, completed:0, total:0, task_id:null, error:null});
  const send = vi.spyOn(httpClient, "json").mockResolvedValue(initial);
  render(<RunDashboard id="r" initial={initial} />);
  fireEvent.click(screen.getByRole("button",{name:/后续故事/}));
  expect(screen.getByText("一键成片 · 第 2 集")).toBeVisible();
  fireEvent.click(screen.getByRole("button",{name:/夜车/}));
  expect(screen.queryByText(/进入工作台|修复后继续/)).toBeNull();
  fireEvent.click(screen.getByRole("button",{name:"重试规划并继续成片"}));
  expect(send).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button",{name:"确认重试本集"}));
  expect(send).toHaveBeenCalledTimes(1);
  expect(send).toHaveBeenCalledWith("/api/episode-runs/r/episodes/pid/retry-plan",
    {method:"POST",body:{retry_key:"original"}});
  await screen.findByText("重试规划并继续成片");
});

it("names the missing prop and only retries the affected asset batch", async () => {
  const initial = videoRun({
    stage:"images", task_status:"partial_failure", completed:22, total:23,
    error:"寻人资料册未取得可用图片", asset_retry_key:"old-key",
    asset_failures:[{label:"寻人资料册",reason:"未取得可用图片，原请求已由供应商结算",retryable:true}],
  });
  initial.status = "attention";
  const send = vi.spyOn(httpClient,"json").mockResolvedValue(videoRun({stage:"images"}));
  render(<RunDashboard id="r" initial={initial} />);
  const row = screen.getByRole("button", {name:/夜车/});
  expect(row).toHaveTextContent("22/23");
  expect(row).toHaveTextContent("寻人资料册");
  fireEvent.click(row);
  expect(screen.getByText(/只补 1 张图，保留已完成的 22 张/)).toBeVisible();
  expect(screen.queryByText("修复后继续")).toBeNull();
  expect(send).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", {name:"重试失败资产并继续成片"}));
  expect(send).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button",{name:"确认重试本集"}));
  expect(send).toHaveBeenCalledTimes(1);
  expect(send).toHaveBeenCalledWith("/api/episode-runs/r/episodes/pid/retry-assets",
    {method:"POST",body:{retry_key:"old-key"}});
  await screen.findByText("暂停制作");
});

it("does not offer a fresh request while an image charge is uncertain", () => {
  const initial = videoRun({
    stage:"images", task_status:"failed", error:"回执待确认",
    asset_failures:[{label:"道具",reason:"供应商回执待确认",retryable:false}],
  });
  initial.status = "attention";
  render(<RunDashboard id="r" initial={initial} />);
  fireEvent.click(screen.getByRole("button",{name:/夜车/}));
  expect(screen.queryByText(/修复后继续|重试失败资产/)).toBeNull();
  expect(screen.getByRole("alert")).toHaveTextContent("供应商回执待确认");
});

it("leaves a new single episode draft idle until its own one-click action", async () => {
  const initial = videoRun({stage:"draft", project_id:null, task_id:null, total:0, task_status:null});
  initial.status = "draft";
  const send = vi.spyOn(httpClient, "json").mockResolvedValue(videoRun({stage:"queued"}));
  render(<RunDashboard id="r" initial={initial} />);
  expect(screen.getByText("待制作 · 共 1 集")).toBeVisible();
  expect(screen.queryByText(/选择集数|剩余 1 集|部分完成/)).toBeNull();
  expect(send).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", {name: "一键成片"}));
  expect(send).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", {name: "确认开始制作"}));
  expect(send).toHaveBeenCalledTimes(1);
  expect(send).toHaveBeenCalledWith("/api/episode-runs/r/episodes/start?append=true", {method:"POST", body:{positions:[0]}});
  await screen.findByText(/已加入 1 集/);
});

it.each([
  ["applied", "已采用自动补全的剧本"],
  ["unchanged", "剧本检查完成，无需补全"],
  ["skipped", "已跳过自动补全，保留原文"],
] as const)("在集详情中显示剧本补全结果 %s", (completion_status, label) => {
  const initial = videoRun({completion_status, stage: "review", task_status: null});
  render(<RunDashboard id={initial.id} initial={initial} />);
  fireEvent.click(screen.getByRole("button", {name: /夜车/}));
  expect(screen.getByText(label)).toBeVisible();
});

function withDrafts(run: Run, count = 59) {
  for (let i = 0; i < count; i++) run.episodes.push({
    title: "待制作" + i, stage: "draft", task_id: null, project_id: null, error: null, completed: 0, total: 0,
  });
  return run;
}

it("一集规划失败时在顶部确认重试该集，不会直接启动另 59 集", async () => {
  const initial = withDrafts(videoRun({stage:"planning", task_status:"failed", error:"规划失败", plan_retry_key:"original"}));
  initial.status = "attention";
  const send = vi.spyOn(httpClient,"json").mockResolvedValue(videoRun({stage: "planning", task_status: "running"}));
  render(<RunDashboard id="r" initial={initial} />);
  expect(screen.getByRole("button", {name: /夜车/})).toHaveAttribute("aria-expanded", "false");
  expect(screen.queryByText("一键成片 · 剩余 59 集")).toBeNull();
  fireEvent.click(screen.getByRole("button",{name:"重试规划并继续成片"}));
  const dialog = screen.getByRole("dialog");
  expect(dialog).toHaveTextContent("仅处理第 1 集");
  expect(dialog).toHaveTextContent("不会启动其余 59 集");
  expect(dialog).toHaveTextContent("按实际用量计费");
  expect(send).not.toHaveBeenCalled();
  fireEvent.click(within(dialog).getByRole("button",{name:"确认重试本集"}));
  expect(send).toHaveBeenCalledTimes(1);
  expect(send).toHaveBeenCalledWith("/api/episode-runs/r/episodes/pid/retry-plan",
    {method:"POST",body:{retry_key:"original"}});
  await screen.findByText("暂停制作");
});

it.each([
  {stage:"planning", plan_retry_key:"  ", error:"规划失败"},
  {stage:"planning", plan_retry_key:"key", error:null},
  {stage:"images", asset_retry_key:"key", error:"待核对", asset_failures:[{label:"车", reason:"回执未知", retryable:false}]},
  {stage:"review", error:null, review_token:"key", task_id:"repair"},
  {stage:"review", error:null, task_id:null},
])("缺少安全回执或审核未结束不提供继续提交 %o", episode => {
  const initial = videoRun(episode);
  initial.status = "attention";
  render(<RunDashboard id="r" initial={initial} />);
  expect(screen.queryByRole("button",{name:/重试规划|重试失败|审核通过并继续成片|继续本集成片/})).toBeNull();
});

it("明确显示等待的单元、项目冻结金额、自动查询时间及人工核对建议", async () => {
  const next = "2099-01-01T01:35:40+00:00";
  const initial = videoRun({
    completed: 1, total: 3, provider_wait: "unconfirmed", provider_wait_reason: "task_missing",
    provider_wait_positions: [1], provider_wait_seconds: 1201, provider_next_check_at: next,
    provider_manual_review: true, retryable_video: true, video_retry_key: "old", error: "未知",
  });
  initial.status = "attention";
  initial.held_units = 3200000;
  const send = vi.spyOn(httpClient, "json").mockResolvedValue(videoRun({
    provider_wait: "checking", provider_wait_reason: "task_missing", provider_wait_positions: [1],
  }));
  render(<RunDashboard id="r" initial={initial} />);
  expect(screen.getByText(/视频单元 2/)).toBeVisible();
  expect(screen.getByText(/暂未查到上游订单/)).toHaveTextContent("已等待 20 分 1 秒");
  expect(screen.getByText(/本项目共冻结/)).toHaveTextContent(/3\.20.*待核对.*不会重新生成/);
  expect(screen.getByText(/下次自动查询/).querySelector("time")).toHaveAttribute("datetime", next);
  expect(screen.getByText(/联系管理员人工核对/)).toBeVisible();
  expect(screen.queryByText(/重试失败单元|修复后继续/)).toBeNull();
  expect(send).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", {name:"重新查询"}));
  expect(send).toHaveBeenCalledTimes(1);
  expect(send).toHaveBeenCalledWith("/api/episode-runs/r/episodes/pid/recheck", {method:"POST"});
  await screen.findByText(/正在查询原任务/);
  expect(screen.queryByText(/重试失败单元|重新查询|下次自动查询/)).toBeNull();
});

it("核对期间显示多个单元，隐藏过期的预约时间，避免误报新提交", () => {
  const initial = videoRun({total:4, provider_wait:"checking", provider_wait_reason:"unconfirmed",
    provider_wait_positions:[0,2], provider_next_check_at:"2099-01-01T03:20:00Z",
    provider_manual_review:false, retryable_video:true, video_retry_key:"stale",
  });
  render(<RunDashboard id="r" initial={initial} />);
  expect(screen.getByText(/视频单元 1、3/)).toBeVisible();
  expect(screen.queryByText(/下次自动查询|联系管理员|重新查询|重试失败单元/)).toBeNull();
});

it("普通供应商进度不出现异常提示、冻结金额或查询入口", () => {
  const initial = videoRun({provider_progress:[{position:0, progress:42}]});
  initial.held_units = 1000000;
  render(<RunDashboard id="r" initial={initial}/>);
  expect(screen.getByText("供应商 42%")).toBeVisible();
  expect(screen.queryByText(/上游订单|冻结|人工核对|重新查询/)).toBeNull();
});
