import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { httpClient } from "../../platform/http/HttpClient";
import { EpisodeTemplates } from "./EpisodeTemplates";

afterEach(() => {cleanup(); vi.restoreAllMocks();});

it("loads a read-only grouped catalog on first expansion", async () => {
  const templates = Array.from({length:22}, (_, i) => ({
    id: String(i+1).padStart(2, "0"), title: "规则" + (i+1), version: "1.0",
    body: "正文" + (i+1), delivery:"仅本阶段", purpose: "测试用途",
  }));
  const read = vi.spyOn(httpClient, "json").mockResolvedValue({templates});
  render(<EpisodeTemplates />);
  expect(read).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText(/内置提示词/));
  await screen.findByRole("navigation",{name:"提示词目录"});
  expect(screen.getAllByRole("button",{name:/规则/})).toHaveLength(22);
  expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button",{name:/22 规则22/}));
  expect(screen.getByRole("button",{name:/22 规则22/})).toHaveAttribute("aria-current","true");
  expect(screen.getByText("正文22")).toBeVisible();
  expect(read).toHaveBeenCalledTimes(1);
  expect(read).toHaveBeenCalledWith("/api/episode-templates", {method:"GET"});
});

it("publishes a new revision only after explicit submission and previews a rollback", async () => {
  const item = {id:"01", title:"全局", body:"强制规则", purpose:"所有阶段", version:"1.0"};
  const changed = {...item,body:"强制规则\n\n测试补充",version:"1.1"};
  const api = vi.spyOn(httpClient, "json")
    .mockResolvedValueOnce({can_manage:true, templates:[item]})
    .mockResolvedValueOnce({versions:[item]})
    .mockResolvedValueOnce(changed)
    .mockResolvedValueOnce({...item,version:"1.2"});
  render(<EpisodeTemplates/>);
  fireEvent.click(screen.getByText(/内置提示词/));
  fireEvent.click(await screen.findByRole("button",{name:"管理版本"}));
  fireEvent.change(await screen.findByLabelText("补充创作指导"),{target:{value:"测试补充"}});
  expect(api).toHaveBeenCalledTimes(2);
  fireEvent.click(screen.getByRole("button",{name:"发布为新版本"}));
  await screen.findByText(/已发布 v1.1/);
  expect(api).toHaveBeenLastCalledWith("/api/episode-templates/01",{
    method:"POST",body:{expected_version:"1.0",body:changed.body}
  });
  fireEvent.click(screen.getByRole("button",{name:"历史版本"}));
  fireEvent.click(screen.getByRole("menuitem",{name:"查看 v1.0"}));
  expect(api).toHaveBeenCalledTimes(3);
  fireEvent.click(screen.getByRole("button",{name:"回退到 v1.0"}));
  await screen.findByText(/已发布 v1.2/);
  expect(api).toHaveBeenLastCalledWith("/api/episode-templates/01",{
    method:"POST",body:{expected_version:"1.1",restore_version:"1.0"}
  });
});
