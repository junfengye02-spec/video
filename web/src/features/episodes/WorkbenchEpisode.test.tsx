import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { httpClient } from "../../platform/http/HttpClient";
import { WorkbenchEpisode } from "./WorkbenchEpisode";
import { batches, type EpisodeState, type Run } from "./episodeBatch";

const token = "e".repeat(64);
const review: EpisodeState = {
  id: "run/one", status: "review", auto: false, review_requests: true, position: 0,
  video_model: "lumen-h3-30s-stitch",
  episode: {stage: "review", review_approved: true, review_token: token, error: null,
    task_id: null, title: "第一集", project_id: "e/first", completed: 0, total: 0},
};
const sent: Run = {
  ...review, status: "running", created_at: "2026-01-01", spent_units: 0, held_units: 0, budget_units: null,
  episodes: [{...review.episode, stage: "images"}],
};

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it("shows an already approved episode on the storyboard and never releases it just by visiting", async () => {
  const call = vi.spyOn(httpClient, "json").mockResolvedValueOnce(review)
    .mockResolvedValueOnce(sent).mockResolvedValue(null);
  render(<WorkbenchEpisode projectId="e/first" disabled={false} />);
  const button = await screen.findByRole("button", {name: "继续本集成片"});
  expect(call).toHaveBeenCalledWith("/api/projects/e%2Ffirst/episode-progress", {method:"GET",signal:expect.anything()});
  expect(call).toHaveBeenCalledTimes(1);
  fireEvent.click(button);
  const dialog = within(screen.getByRole("dialog"));
  expect(dialog.getByText(/生成视频前仍需你确认/)).toBeVisible();
  expect(call).toHaveBeenCalledTimes(1);
  fireEvent.click(dialog.getByRole("button", {name: "继续本集成片"}));
  await waitFor(() => expect(call).toHaveBeenCalledWith(
    "/api/episode-runs/run%2Fone/episodes/e%2Ffirst/continue-review",
    {method:"POST",body:{review_token:token}},
  ));
  expect(call.mock.calls.filter(([,o]) => o?.method === "POST")).toHaveLength(1);
});

it("requires confirmation for the retry and never starts draft episodes", async () => {
  const state = {...review, auto:true, review_requests:false, status:"attention",
    episode:{...review.episode, stage:"planning", error:"未扣费", plan_retry_key:token, task_id:"task"}};
  vi.spyOn(batches, "progress").mockResolvedValue(state);
  const call = vi.spyOn(batches, "retryPlan").mockResolvedValue(sent);
  const start = vi.spyOn(batches, "continueEpisodes");
  render(<WorkbenchEpisode projectId="e/first" disabled={false}/>);
  const button = await screen.findByText("重试规划并继续成片");
  fireEvent.click(button);
  const dialog = within(screen.getByRole("dialog"));
  fireEvent.click(dialog.getByText("返回"));
  expect(call).not.toHaveBeenCalled();
  fireEvent.click(button);
  fireEvent.click(within(screen.getByRole("dialog")).getByText("重试规划并继续成片"));
  await waitFor(() => expect(call).toHaveBeenCalledWith(review.id, "e/first", token));
  expect(start).not.toHaveBeenCalled();
});

it("shows only the current plan in a video confirmation and blocks a stale submission", async () => {
  vi.spyOn(batches, "progress").mockResolvedValue({...review,status:"requests",
    episode:{...review.episode,stage:"requests",plan_id:"p1",units:[]}});
  const confirm = vi.spyOn(batches,"confirmEpisode").mockRejectedValue(new Error("本集方案已变化"));
  render(<WorkbenchEpisode projectId="e/first" disabled={false}/>);
  fireEvent.click(await screen.findByText("确认并生成本集成片"));
  expect(confirm).not.toHaveBeenCalled();
  fireEvent.click(within(screen.getByRole("dialog")).getByText("确认并生成本集成片"));
  expect(await screen.findByText("本集方案已变化")).toBeVisible();
  expect(confirm).toHaveBeenCalledWith(review.id, "e/first", "p1");
});

it("won't submit with unsaved workbench changes", async () => {
  vi.spyOn(batches, "progress").mockResolvedValue(review);
  render(<WorkbenchEpisode projectId="e/first" disabled />);
  expect(await screen.findByRole("button", {name:"继续本集成片"})).toBeDisabled();
});

it("shows no paid action without a safe retry or approval token", async () => {
  vi.spyOn(batches, "progress").mockResolvedValue({...review,status:"attention",
    episode:{...review.episode, stage:"videos", error:"等待回执",provider_wait:"checking"}});
  render(<WorkbenchEpisode projectId="e/first" disabled={false} />);
  await screen.findByText("等待回执");
  expect(screen.queryByText(/重试|继续成片/)).toBeNull();
});
