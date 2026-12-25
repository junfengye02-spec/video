import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { setCsrfToken } from "../../platform/http/HttpClient";
import { chooseSelectMenuOption } from "../../test/selectMenu";
import { ScriptCleanupPanel } from "./ScriptCleanupPanel";

const model = "gpt-6.3-astra";
const path = "/api/script-cleanup/settings";

afterEach(() => {
  cleanup();
  setCsrfToken(null);
  vi.unstubAllGlobals();
});

it("requires an explicit save and sends the selected text model with CSRF", async () => {
  setCsrfToken("session-token");
  const fetcher = vi.fn(async (url: string, init: RequestInit) => {
    if (url === "/api/generation/models?capability=text") {
      return Response.json({ capability: "text", models: [model, "other-text"] });
    }
    if (url !== path) throw new Error("unexpected endpoint");
    return Response.json(init.method === "GET" ? { model, enabled: false } : JSON.parse(String(init.body)));
  });
  vi.stubGlobal("fetch", fetcher);
  render(<ScriptCleanupPanel />);
  const toggle = await screen.findByRole("checkbox", { name: "默认启用剧本清洗" });
  expect(toggle).not.toBeChecked();
  expect(await screen.findByRole("button", { name: "清洗模型" })).toHaveTextContent(model);
  const save = screen.getByRole("button", { name: "保存清洗设置" });
  expect(save).toBeDisabled();
  fireEvent.click(toggle);
  chooseSelectMenuOption("清洗模型", "other-text");
  expect(fetcher).toHaveBeenCalledTimes(2);
  fireEvent.click(save);
  fireEvent.click(save);
  await waitFor(() => expect(screen.getByText("全站清洗设置已保存。")).toBeVisible());
  expect(fetcher).toHaveBeenCalledTimes(3);
  const [url, init] = fetcher.mock.calls[2];
  expect(url).toBe(path);
  expect(init.method).toBe("PUT");
  expect(JSON.parse(String(init.body))).toEqual({ model: "other-text", enabled: true });
  expect(new Headers(init.headers).get("X-CSRF-Token")).toBe("session-token");
  expect(save).toBeDisabled();
});

it("keeps the saved model and allows disabling cleanup during a catalog outage", async () => {
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) =>
    url === path ? Response.json({ model, enabled: init.method === "GET" }) : new Response(null, {status:503}));
  render(<ScriptCleanupPanel />);
  expect(await screen.findByText(/无法读取文本模型/)).toBeVisible();
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.click(screen.getByRole("button", { name: "保存清洗设置" }));
  expect(await screen.findByText("全站清洗设置已保存。")).toBeVisible();
});
