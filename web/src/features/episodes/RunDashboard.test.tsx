import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import type { Run } from "./episodeBatch";
import { RunDashboard } from "./RunDashboard";

afterEach(cleanup);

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
