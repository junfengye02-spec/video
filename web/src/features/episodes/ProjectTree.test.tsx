import { afterEach, expect, it, vi } from "vitest";
import {cleanup, fireEvent, render, screen, within} from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { ProjectsPage } from "../../pages/ProjectsPage";
import { projectRepository } from "../projects/ProjectRepository";
import { batches, type EpisodeProgress, type Run } from "./episodeBatch";

afterEach(()=> {cleanup();vi.restoreAllMocks();});
const episode: EpisodeProgress = {
  title:"第一集 · 雨夜", plan_id:"p1", project_id:"child", task_id:null, error:null,
  stage:"requests", completed:0, total:0, shots:2, timeline_seconds:8,
  units:[{id:"unit",shots:["s1","s2"],scene:"scene",requested:8,timeline:8,predecessor:null}],
};
const run: Run = {
  id:"story", status:"requests", created_at:"2026-01-01T12:00:00Z", auto:true, video_model:"sample",
  budget_units:12000000, spent_units:3000, held_units:0, episodes:[
    episode, {...episode,title:"第二集 · 清晨",plan_id:"p2", project_id:"child2"},
  ],
};

function home(data = run) {
  vi.spyOn(batches,"list").mockResolvedValue({runs:[{
    id:run.id,title:"渡口",status:data.status,created_at:run.created_at,episode_count:data.episodes.length,
    completed_count:data.episodes.filter(e => e.stage === "complete").length,project_ids:["child","child2"],
  }]});
  vi.spyOn(projectRepository,"list").mockResolvedValue([{
    id:"child",title:"重复子项目",updatedAt:run.created_at,hasFinalRender:false,cover:null,shotCount:2,
  }]);
  const load = vi.spyOn(batches,"get").mockResolvedValue(data);
  render(<MemoryRouter future={{ v7_relativeSplatPath: true, v7_startTransition: true }}><ProjectsPage/></MemoryRouter>);
  return load;
}

it("renders one project per script and keeps the episode controls independent and initially collapsed",async()=>{
  const load=home();
  const project=await screen.findByRole("button",{name:/渡口/});
  expect(project).toHaveAttribute("aria-expanded","false");
  expect(load).not.toHaveBeenCalled();
  expect(screen.queryByText("重复子项目")).not.toBeInTheDocument();
  expect(screen.queryByText(/第一集/)).not.toBeInTheDocument();
  fireEvent.click(project);
  const first=await screen.findByRole("button",{name:/第一集/});
  const second=screen.getByRole("button",{name:/第二集/});
  expect(load).toHaveBeenCalledTimes(1);
  expect(first).toHaveAttribute("aria-expanded","false");
  expect(second).toHaveAttribute("aria-expanded","false");
  fireEvent.click(first);
  expect(screen.getByRole("link",{name:"进入工作台"})).toHaveAttribute("href","/projects/child/storyboard");
  expect(second).toHaveAttribute("aria-expanded","false");
  fireEvent.click(second);
  expect(screen.getAllByText("进入工作台")).toHaveLength(2);
  fireEvent.click(first);
  expect(screen.getByRole("link",{name:"进入工作台"})).toHaveAttribute("href","/projects/child2/storyboard");
  fireEvent.click(project);
  expect(screen.queryByText(/第二集/)).not.toBeInTheDocument();
  fireEvent.click(project);
  expect(await screen.findByRole("button",{name:/第二集/})).toHaveAttribute("aria-expanded","false");
});

it("sends only the edited episode and its preview identity when moving a boundary",async()=>{
  home();
  const regroup=vi.spyOn(batches,"regroup").mockResolvedValue(run);
  const control=vi.spyOn(batches,"control");
  fireEvent.click(await screen.findByText("渡口"));
  fireEvent.click(await screen.findByText(/第一集/));
  const summary=screen.getByText("调整分镜组合");
  fireEvent.click(summary);
  const editor=within(summary.closest("details")!);
  fireEvent.click(editor.getByRole("button",{name:"切分"}));
  fireEvent.click(editor.getByText("重新规划并核对"));
  expect(regroup).toHaveBeenCalledWith("story",0,"p1",{force_cut_after:["s1"],force_merge_after:[]});
  expect(control).not.toHaveBeenCalled();
  await screen.findByRole("button",{name:"核对 2 集视频"});
});

it("keeps partially delivered scripts in pending and lets users export completed episodes",async()=>{
  home({...run, status:"complete",episodes:[{...episode,stage:"complete"},{...episode,stage:"draft",project_id:null}]});
  await screen.findByText("待续制");
  fireEvent.click(screen.getByRole("button",{name:/^已完成/}));
  expect(screen.queryByText("渡口")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button",{name:/待处理/}));
  fireEvent.click(screen.getByText("渡口"));
  expect(await screen.findByRole("link",{name:"下载已完成"})).toHaveAttribute("href","/api/episode-runs/story/export");
});

it("resumes only checked drafts and keeps completed episodes out of the request", async () => {
  const draft = {...episode,stage:"draft",project_id:null};
  const data = {...run, status:"complete",episodes:[{...episode,stage:"complete"},draft,draft,draft]};
  home(data);
  const submit = vi.spyOn(batches, "continueEpisodes").mockResolvedValue({...data,status:"running"});
  fireEvent.click(await screen.findByText("渡口"));
  fireEvent.click(await screen.findByRole("button", { name: "选择集数" }));
  fireEvent.click(screen.getByRole("checkbox",{name:/^第 3 集/}));
  expect(submit).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button",{name:"开始生成这 2 集"}));
  expect(submit).toHaveBeenCalledWith("story",[1,3]);
  await screen.findByText("暂停制作");
});

it("opens all pending plans together from the project row without submitting", async () => {
  home();
  const send = vi.spyOn(batches,"control").mockResolvedValue({...run, status:"running"});
  fireEvent.click(await screen.findByRole("button",{name:"核对视频"}));
  const dialog = await screen.findByRole("dialog",{name:"核对 2 集视频"});
  expect(send).not.toHaveBeenCalled();
  fireEvent.click(within(dialog).getByText("确认并生成这 2 集视频"));
  expect(send).toHaveBeenCalledWith("story","confirm",["p1","p2"]);
  await screen.findByText("暂停制作");
});

it("resumes a paused project once, only from its primary action", async () => {
  home({...run,status:"paused"});
  const send=vi.spyOn(batches,"control").mockResolvedValue({...run,status:"running"});
  fireEvent.click(await screen.findByRole("button",{name:"继续制作"}));
  await screen.findByText("暂停制作");
  expect(send).toHaveBeenCalledTimes(1);
  expect(send).toHaveBeenCalledWith("story","resume");
});
