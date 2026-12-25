import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { downloadBlob } from "../../utils/downloadBlob";
vi.mock("../../utils/downloadBlob", () => ({ downloadBlob: vi.fn() }));

import { EpisodeCanvas } from "./EpisodeCanvas";
import { projectRepository } from "../projects/ProjectRepository";
import { generationService } from "../generation/GenerationService";
import type { ShortDramaProjectResponse } from "../../domain/types";

vi.mock("../projects/ProjectRepository", () => ({ projectRepository: { refresh: vi.fn() } }));
vi.mock("../generation/GenerationService", () => ({
  generationService: { saveShot: vi.fn(), updatePlannedAssetPrompt: vi.fn() },
}));

const props = { projectId: "p1", units: [
  { id: "A", shots: ["s1"], scene: "外景", requested: 4, timeline: 4, predecessor: null },
  { id: "B", shots: ["s2"], scene: "室内", requested: 5, timeline: 3, predecessor: "A" },
] };
const fixture = {
  project: { id: "p1", title: "雨夜" },
  series_bible: { assets: [{id:"a", label:"铁盒", kind:"prop", prompt:"红封条", shot_ids:["s2"]}] },
  storyboard: { shots: [
    {id:"s1", beat:"门外", prompt:"推门", asset_ids:[]},
    {id:"s2", beat:"交接", prompt:"按住盒盖", asset_ids:["a"]},
  ] },
  creative_workflow: { phase:"approved", planned_asset_ids:["a"] },
} as unknown as ShortDramaProjectResponse;

afterEach(cleanup);

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(projectRepository.refresh).mockResolvedValue(fixture);
});

it("shows dependencies and zoom without starting a generation", async () => {
  render(<EpisodeCanvas {...props} editable={false} />);
  fireEvent.click(await screen.findByRole("button", { name: "单元 2" }));
  expect(screen.getByText(/承接单元 1/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", {name:"放大画布"}));
  fireEvent.click(screen.getByRole("button", {name:"镜头 2"}));
  expect(screen.getByLabelText("提示词")).toHaveValue("按住盒盖");
  expect(screen.getByLabelText("提示词")).toHaveAttribute("readonly");
  expect(screen.getByRole("link", {name:/分镜/})).toHaveAttribute("href", "/projects/p1/storyboard");
  expect(generationService.saveShot).not.toHaveBeenCalled();
});

it("saves only the selected shot or planned asset", async () => {
  render(<EpisodeCanvas {...props} editable />);
  fireEvent.click(await screen.findByRole("button", {name:"镜头 2"}));
  fireEvent.change(screen.getByLabelText("提示词"), {target:{ value:"退手" }});
  fireEvent.click(screen.getByRole("button", { name:"保存提示词" }));
  await waitFor(() => expect(generationService.saveShot).toHaveBeenCalledWith("p1","s2",{prompt:"退手"}));
  fireEvent.click(screen.getByRole("button", {name:"铁盒"}));
  fireEvent.change(screen.getByLabelText("提示词"), {target:{ value:"封条完好" }});
  fireEvent.click(screen.getByRole("button", { name:"保存提示词" }));
  await waitFor(() => expect(generationService.updatePlannedAssetPrompt).toHaveBeenCalledWith("p1","a",{prompt:"封条完好"}));
});

it("keeps unapproved plans read-only", async () => {
  vi.mocked(projectRepository.refresh).mockResolvedValueOnce({...fixture, creative_workflow:undefined});
  render(<EpisodeCanvas {...props} editable />);
  fireEvent.click(await screen.findByRole("button", {name:"镜头 2"}));
  expect(screen.getByLabelText("提示词")).toHaveAttribute("readonly");
});

it("shows the immediate handoff and does not unlock protected shots", async () => {
  const [first, second] = fixture.storyboard.shots;
  const locked = {...first, locked: true};
  vi.mocked(projectRepository.refresh).mockResolvedValueOnce({
    ...fixture, storyboard: {shots:[locked, second]},
    consistency_report: {score:100, issues:[
      {shot_id:"s1", code:"missing_dialogue", severity:"warning", message:"原句待核对"},
    ]},
  });
  render(<EpisodeCanvas {...props} editable />);
  expect(await screen.findByText("原句待核对")).toBeInTheDocument();
  expect(screen.getByText(/复核单元 2/)).toBeInTheDocument();
  expect(screen.getByText(/未核验/)).toBeInTheDocument();
  expect(screen.getByLabelText("提示词")).toHaveAttribute("readonly");
  expect(generationService.saveShot).not.toHaveBeenCalled();
});

it("restores a prior prompt as an unsaved draft and exports only the saved plan", async () => {
  const shot = {...fixture.storyboard.shots[0], history:[
    {version:1, prompt:"初稿"}, {version:2, prompt:"推门"},
  ]} as ShortDramaProjectResponse["storyboard"]["shots"][number];
  vi.mocked(projectRepository.refresh).mockResolvedValueOnce({
    ...fixture, storyboard: {shots:[shot]},
  });
  render(<EpisodeCanvas {...props} editable />);
  fireEvent.click(await screen.findByText("载入历史提示词"));
  fireEvent.click(screen.getByRole("button",{name:"版本 1"}));
  expect(screen.getByLabelText("提示词")).toHaveValue("初稿");
  fireEvent.click(screen.getByRole("button", {name:"导出画布"}));
  expect(downloadBlob).toHaveBeenCalledWith(expect.any(Blob), "雨夜.zip");
  expect(generationService.saveShot).not.toHaveBeenCalled();
});
