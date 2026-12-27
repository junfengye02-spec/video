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
  fireEvent.click(await screen.findByRole("button", { name: "选择待制作集数 · 3 集" }));
  fireEvent.click(screen.getByRole("button", {name:"全选"}));
  fireEvent.click(screen.getByRole("checkbox",{name:/^第 3 集/}));
  expect(submit).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button",{name:"开始生成这 2 集"}));
  expect(submit).not.toHaveBeenCalled();
  expect(screen.getByRole("dialog")).toHaveTextContent("第 2、4 集");
  fireEvent.click(screen.getByRole("button",{name:"确认开始制作"}));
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
  expect(send).not.toHaveBeenCalled();
  fireEvent.click(await screen.findByRole("button",{name:"确认恢复制作"}));
  await screen.findByText("暂停制作");
  expect(send).toHaveBeenCalledTimes(1);
  expect(send).toHaveBeenCalledWith("story","resume");
});

it.each([
  [false, "审核通过并继续成片"],
  [true, "继续本集成片"],
] as const)("审核入口只继续指定集，保留视频确认和其余 59 集草稿（%s）", async (approved, label) => {
  const data: Run = {...run, status: "review", auto: false, review_requests: true, episodes: [
    {...episode, stage:"review", review_token:"review-version", review_approved:approved},
    ...Array.from({length:59}, () => ({...episode, stage:"draft", project_id:null})),
  ]};
  home(data);
  const control = vi.spyOn(batches, "control");
  const more = vi.spyOn(batches, "continueEpisodes");
  const submit = vi.spyOn(batches, "continueReview").mockResolvedValue({...data, status:"running"});
  fireEvent.click(await screen.findByText("渡口"));
  fireEvent.click(await screen.findByRole("button",{name:label}));
  if (approved) {
    expect(screen.getAllByText(/待继续/).length).toBeGreaterThan(0);
    expect(screen.queryByText("待审核")).not.toBeInTheDocument();
  }
  const dialog = screen.getByRole("dialog");
  expect(dialog).toHaveTextContent("生成视频前仍需你确认");
  expect(dialog).toHaveTextContent("不会启动其余 59 集");
  expect(submit).not.toHaveBeenCalled();
  fireEvent.click(within(dialog).getByRole("button", {name:"返回"}));
  expect(submit).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button",{name:label}));
  fireEvent.click(screen.getByRole("button",{name:"确认继续本集"}));
  expect(submit).toHaveBeenCalledWith("story", "child", "review-version");
  expect(submit).toHaveBeenCalledTimes(1);
  expect(control).not.toHaveBeenCalled();
  expect(more).not.toHaveBeenCalled();
  await screen.findByText("暂停制作");
});

it("多集等待视频确认时能仅确认其中一集，并保留原批量入口", async () => {
  home();
  const all = vi.spyOn(batches, "control");
  const current = vi.spyOn(batches, "confirmEpisode").mockResolvedValue({...run, status:"running"});
  fireEvent.click(await screen.findByText("渡口"));
  fireEvent.click(await screen.findByText(/第二集/));
  expect(screen.getByRole("button", {name: "核对 2 集视频"})).toBeVisible();
  fireEvent.click(screen.getByRole("button", {name:"确认并生成本集成片"}));
  const dialog = screen.getByRole("dialog", {name: "核对第 2 集视频"});
  expect(dialog).toHaveTextContent("仅生成第 2 集视频并合成");
  expect(dialog).not.toHaveTextContent("雨夜");
  expect(current).not.toHaveBeenCalled();
  fireEvent.click(within(dialog).getByRole("button", {name:"确认生成第 2 集成片"}));
  expect(current).toHaveBeenCalledWith("story","child2","p2");
  expect(all).not.toHaveBeenCalled();
  await screen.findByText("暂停制作");
});

it("同一项目有待确认视频时，其他集的方案审核仍可独立继续", async () => {
  home({...run, auto:false, review_requests:true, episodes: [
    episode, {...episode, project_id:"p2", stage:"review", review_token:"current-version"},
  ]});
  const submit = vi.spyOn(batches,"continueReview").mockResolvedValue({...run,status:"running"});
  const videos = vi.spyOn(batches,"control");
  fireEvent.click(await screen.findByText("渡口"));
  expect(await screen.findByRole("button",{name:"核对 1 集视频"})).toBeVisible();
  fireEvent.click(screen.getByRole("button",{name:"审核通过并继续成片"}));
  expect(screen.getByRole("dialog")).toHaveTextContent("仅处理第 2 集");
  fireEvent.click(screen.getByRole("button",{name:"确认继续本集"}));
  expect(submit).toHaveBeenCalledWith("story","p2","current-version");
  expect(videos).not.toHaveBeenCalled();
  await screen.findByText("暂停制作");
});
