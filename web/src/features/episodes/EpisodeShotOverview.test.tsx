import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { ShortDramaProjectResponse } from "../../domain/types";
import { EpisodeShotOverview } from "./EpisodeShotOverview";

afterEach(cleanup);

function story(count: number) {
  return {
    project: { id: "p" }, series_bible: {assets: []},
    storyboard: {shots: Array.from({length: count}, (_, i) => ({
      id: String(i), scene_id: i < 2 ? "渡口" : "室内", beat: "动作" + i,
      recommended_duration_seconds: i === 2 ? null : 4,
      dialogue: i === 1 ? [{ speaker: "林岚", text: "这盒子，我没开过。" }] : [],
    }))},
  } as unknown as ShortDramaProjectResponse;
}

it("lists all shots, then filters by dialogue without renumbering or opening the editor", () => {
  const open = vi.fn();
  render(<EpisodeShotOverview project={story(80)} units={[]} onEdit={open} />);
  expect(screen.getByRole("button", {name: "紧凑"})).toHaveAttribute("aria-pressed", "true");
  expect(screen.getAllByRole("button", {name: /^查看镜头/})).toHaveLength(80);
  expect(screen.queryByText("00:08–00:12")).toBeNull();
  fireEvent.change(screen.getByRole("searchbox"), {target: {value: "没开过"}});
  expect(open).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", {name: /^查看镜头 02/}));
  expect(open).toHaveBeenCalledWith("1");
  expect(screen.getByText("00:04–00:08")).toBeVisible();
});

it("groups consecutive shots, distinguishing requested time from used time and tail-frame handoff", () => {
  render(<EpisodeShotOverview project={story(3)} units={[
    {id:"a", shots:["0"], scene:null, requested:5, timeline:4, predecessor:null},
    {id:"b", shots:["1"], scene:null, requested:4, timeline:4, predecessor:"a"},
  ]} />);
  expect(screen.getByText("采用 4 秒 / 请求 5 秒")).toBeInTheDocument();
  expect(screen.getByText("承接单元 01 尾帧")).toBeInTheDocument();
  expect(screen.getByText("未分配视频单元")).toBeInTheDocument();
  expect(screen.queryByText("约 8 秒")).toBeNull();
});

it("filters failed shots and restores the full list without opening the editor", () => {
  const project = story(3);
  project.storyboard.shots[1].status = "failed";
  const open = vi.fn();
  render(<EpisodeShotOverview project={project} units={[]} onEdit={open} />);
  const toggle = screen.getByRole("button", {name: "只看异常"});
  fireEvent.click(toggle);
  expect(screen.getAllByRole("button", {name: /^查看镜头/})).toHaveLength(1);
  expect(screen.getByRole("button", {name: /^查看镜头 02/})).toBeVisible();
  fireEvent.click(toggle);
  expect(screen.getAllByRole("button", {name: /^查看镜头/})).toHaveLength(3);
  expect(open).not.toHaveBeenCalled();
});

it("shows the carried state, offscreen cue and independent camera without promising a tail", () => {
  const project = story(2);
  const second = project.storyboard.shots[1];
  second.staging = { start_state: "信封尚未交出", end_state: "信封落桌", silent_characters: ["阿芸"] };
  second.dialogue![0].voice_kind = "offscreen";
  render(<EpisodeShotOverview project={project} units={[
    { id: "a", shots: ["0"], scene: "渡口", requested: 4, timeline: 4, predecessor: null },
    { id: "b", shots: ["1"], scene: "渡口", requested: 4, timeline: 4, predecessor: "a", inherit_tail: false },
  ]} />);
  expect(screen.getByText("按序生成 · 独立起幅")).toBeInTheDocument();
  expect(screen.getByText(/信封尚未交出 → 信封落桌 · 阿芸全镜静默/)).toBeVisible();
  expect(screen.getByText(/林岚 · 画外音/)).toBeVisible();
  expect(screen.queryByText(/承接单元/)).toBeNull();
});
