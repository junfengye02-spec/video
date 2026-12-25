import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { httpClient } from "../../platform/http/HttpClient";
import { EpisodeAssets } from "./EpisodeAssets";
import type { EpisodeProgress } from "./episodeBatch";

const episode: EpisodeProgress = {
  title: "第 1 集", project_id: "first", task_id: null, stage: "planning",
  completed: 0, total: 0, error: null,
};
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it("exposes resources even before there are any storyboard shots", async () => {
  const read = vi.spyOn(httpClient,"json").mockResolvedValue({
    series_bible: {assets:[{kind:"prop",id:"p",label:"车票", reference_images:[]}]},
    storyboard: {shots:[]},
  });
  render(<EpisodeAssets episode={episode}/>);
  expect(await screen.findByText("车票")).toBeVisible();
  expect(screen.getByText("待配图")).toBeVisible();
  expect(screen.getByRole("link",{name:"管理本集资产"})).toHaveAttribute("href","/projects/first/resources");
  expect(read).toHaveBeenCalledTimes(1);
});

it("distinguishes actual unit bindings from shot associations, including a missing thumbnail", async () => {
  vi.spyOn(httpClient,"json").mockResolvedValue({
    series_bible: {assets:[
      {kind:"prop",id:"p",label:"车票",reference_images:["assets/images/ticket.png"]},
      {kind:"scene",id:"s",label:"车站",reference_images:[],shot_ids:["s1"]},
    ]},
    storyboard: {shots:[{id:"s1",asset_ids:["p"]}]},
  });
  render(<EpisodeAssets episode={{...episode, stage:"complete", units:[{
    id:"u",scene:"station",shots:["s1"],requested:4,timeline:4,predecessor:null,reference_ids:["p"],
  }]}}/>);
  const image=await screen.findByAltText("车票参考图");
  expect(screen.getByText("参考图已就绪 1 / 2")).toBeInTheDocument();
  expect(screen.getByText("已绑定单元 1")).toBeInTheDocument();
  expect(screen.getByText("关联镜头 1")).toBeInTheDocument();
  fireEvent.error(image);
  expect(screen.getByText("参考图已就绪 0 / 2")).toBeInTheDocument();
  expect(screen.getByText("需检查参考图")).toBeInTheDocument();
});

it("reports missing linkage separately from episodes that have not started", () => {
  const read = vi.spyOn(httpClient,"json");
  const {rerender}=render(<EpisodeAssets episode={{...episode,stage:"complete",project_id:null}}/>);
  expect(screen.getByText(/资产关联暂不可用/)).toBeInTheDocument();
  rerender(<EpisodeAssets episode={{...episode,stage:"queued",project_id:null}}/>);
  expect(screen.getByText(/本集正在排队/)).toBeInTheDocument();
  expect(read).not.toHaveBeenCalled();
});

it("opens the original image from an episode, allows download and closes on Escape", async () => {
  vi.spyOn(httpClient,"json").mockResolvedValue({
    series_bible: {assets:[{kind:"scene",id:"s",label:"车站",reference_images:["assets/images/station.webp"]}]},
  });
  render(<EpisodeAssets episode={episode} />);
  fireEvent.click(await screen.findByRole("button", {name:"放大预览 车站"}));
  const link = screen.getByRole("link", {name:"下载原图"});
  expect(link).toHaveAttribute("href", "/api/projects/first/media/assets/images/station.webp");
  expect(link).toHaveAttribute("download", "车站.webp");
  fireEvent.keyDown(screen.getByRole("dialog"), {key:"Escape"});
  expect(screen.queryByRole("dialog")).toBeNull();
});
