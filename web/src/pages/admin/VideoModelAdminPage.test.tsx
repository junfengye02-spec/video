import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AuthRequestError } from "../../auth/api";
import { VideoModelAdminPage } from "./VideoModelAdminPage";

const serviceMocks = vi.hoisted(() => ({
  deleteAdminVideoModelDuration: vi.fn(),
  listAdminVideoModels: vi.fn(),
  updateAdminVideoModelDuration: vi.fn(),
}));

vi.mock("../../features/admin/videoModels", () => serviceMocks);
vi.mock("../../features/admin/scriptCleanup", () => ({
  getCleanupSettings: async () => ({ enabled: false, model: "text-model" }),
}));
vi.mock("../../features/generation/GenerationService", () => ({
  generationService: { listModels: async () => ({ capability: "text", models: ["text-model"] }) },
}));

const catalog = {
  provider: "newapi" as const,
  catalog_refresh_status: "ok" as const,
  catalog_error_code: null,
  models: [{
    provider: "newapi",
    model_id: "configured-model-with-a-very-long-provider-identifier-v3",
    catalog_status: "available" as const,
    configuration_status: "configured" as const,
    call_duration_seconds: 10,
    version: 3,
    profile_revision: "video-model-duration-v3-long-revision",
    updated_by: "admin-1",
    updated_at: "2026-07-28T08:00:00Z",
  }, {
    provider: "newapi",
    model_id: "catalog-only-model",
    catalog_status: "available" as const,
    configuration_status: "unconfigured" as const,
    call_duration_seconds: null,
    version: null,
    profile_revision: null,
    updated_by: null,
    updated_at: null,
  }, {
    provider: "newapi",
    model_id: "removed/model-v1",
    catalog_status: "missing_from_catalog" as const,
    configuration_status: "configured" as const,
    call_duration_seconds: 5,
    version: 2,
    profile_revision: "video-model-duration-v2",
    updated_by: "admin-2",
    updated_at: "2026-07-27T08:00:00Z",
  }],
};

beforeEach(() => {
  serviceMocks.deleteAdminVideoModelDuration.mockReset().mockResolvedValue(undefined);
  serviceMocks.listAdminVideoModels.mockReset();
  serviceMocks.updateAdminVideoModelDuration.mockReset();
  Object.defineProperty(window.navigator, "language", {
    configurable: true,
    value: "zh-CN",
  });
  serviceMocks.listAdminVideoModels.mockResolvedValue(catalog);
  serviceMocks.updateAdminVideoModelDuration.mockResolvedValue({
    provider: "newapi",
    model_id: catalog.models[0].model_id,
    configuration_status: "configured",
    call_duration_seconds: 12,
    version: 4,
    profile_revision: "video-model-duration-v4-new-revision",
    updated_by: "admin-1",
    updated_at: "2026-07-28T09:00:00Z",
  });
});

afterEach(cleanup);

describe("VideoModelAdminPage", () => {
  it("shows API-backed configured, unconfigured, and catalog-missing states", async () => {
    render(<VideoModelAdminPage />);

    expect(await screen.findByRole("heading", { name: "视频模型时长" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "剧本清洗" })).toBeInTheDocument();
    expect(screen.getAllByText("已配置")).toHaveLength(2);
    expect(screen.getByText("未配置")).toBeInTheDocument();
    expect(screen.getByText("目录已缺失")).toBeInTheDocument();
    expect(screen.getByText("video-model-duration-v3-long-revision")).toBeInTheDocument();
    expect(screen.getByText("尚未配置")).toBeInTheDocument();

    fireEvent.change(screen.getByRole("searchbox", { name: "按模型 ID 搜索" }), {
      target: { value: "catalog-only" },
    });
    expect(screen.getByText("catalog-only-model")).toBeInTheDocument();
    expect(screen.queryByText("removed/model-v1")).not.toBeInTheDocument();
  });

  it.each([[null, true], [6, true], [1, false]] as const)("preserves limit %s and multi-shot %s", async (limit, multi) => {
    const model = catalog.models[0];
    if (limit) serviceMocks.listAdminVideoModels.mockResolvedValueOnce({
      ...catalog, models: [{...model, operation_rules: {text_to_video: {
        call_duration_seconds: 10, max_narrative_beats_per_unit: limit, supports_multi_shot_prompt: multi,
      }}}],
    });
    render(<VideoModelAdminPage />);
    fireEvent.change(await screen.findByLabelText(model.model_id + " · 输入模式"), {target: {value: "text_to_video"}});
    expect(screen.getByLabelText("段内切镜")).toHaveProperty("checked", multi);
    expect(screen.getByLabelText("最多镜数")).toHaveValue(limit);
    const review = screen.getAllByRole("button", { name: "复核变更" })[0];
    expect(review).toBeDisabled();
    fireEvent.change(screen.getByLabelText("验证状态"), {target: {value: "verified"}});
    fireEvent.click(review);
    const dialog = screen.getByRole("dialog", { name: "确认 " + model.model_id });
    expect(dialog).toHaveTextContent("最多镜数 " + (limit ?? "不限"));
    fireEvent.change(within(dialog).getByLabelText("变更原因"), {target: {value: "配置多镜"}});
    fireEvent.click(within(dialog).getByRole("button", {name: "保存时长"}));
    await waitFor(() => expect(serviceMocks.updateAdminVideoModelDuration).toHaveBeenCalledWith(
      model.model_id, expect.objectContaining({ operation_rules: {text_to_video: expect.objectContaining({
        supports_multi_shot_prompt: multi, max_narrative_beats_per_unit: limit,
      })}}),
    ));
  });

  it.each([["muse-video-2.0", true], ["lumen-h3-30s-stitch", true], ["Muse 2 Video", false]] as const)(
    "respects the image-to-video start-frame default for %s", async (modelId, expected) => {
      serviceMocks.listAdminVideoModels.mockResolvedValueOnce({
        ...catalog, models: [{ ...catalog.models[0], model_id: modelId }],
      });
      render(<VideoModelAdminPage />);
      fireEvent.change(await screen.findByLabelText(modelId + " · 输入模式"), {target: {value: "image_to_video"}});
      expect(screen.getByLabelText("首帧绑定")).toHaveProperty("checked", expected);
      expect(screen.getByLabelText("最多镜数")).toHaveAttribute("placeholder", "不限");
      expect(screen.getByRole("button", {name: "复核变更"})).toBeDisabled();
    },
  );

  it("requires confirmation and a reason before saving, then shows the new version", async () => {
    render(<VideoModelAdminPage />);
    const modelId = catalog.models[0].model_id;
    const input = await screen.findByLabelText(`${modelId} 的单次生成时长`);
    fireEvent.change(input, { target: { value: "12" } });
    fireEvent.click(screen.getAllByRole("button", { name: "复核变更" })[0]);

    const dialog = screen.getByRole("dialog", { name: `确认 ${modelId}` });
    const confirm = within(dialog).getByRole("button", { name: "保存时长" });
    expect(confirm).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText("变更原因"), {
      target: { value: "供应商文档与实测结果一致" },
    });
    fireEvent.click(confirm);

    await waitFor(() => expect(serviceMocks.updateAdminVideoModelDuration).toHaveBeenCalledWith(
      modelId,
      {
        call_duration_seconds: 12,
        expected_version: 3,
        reason: "供应商文档与实测结果一致",
      },
    ));
    expect(await screen.findByText(`${modelId} 已保存为 v4。`)).toBeInTheDocument();
    expect(screen.getByText("v4")).toBeInTheDocument();
    expect(screen.getByText("video-model-duration-v4-new-revision")).toBeInTheDocument();
  });

  it("reloads the latest version after an optimistic-lock conflict", async () => {
    const latestCatalog = {
      ...catalog,
      models: catalog.models.map((item) => item.model_id === catalog.models[0].model_id
        ? { ...item, version: 4, call_duration_seconds: 11 }
        : item),
    };
    serviceMocks.listAdminVideoModels
      .mockResolvedValueOnce(catalog)
      .mockResolvedValueOnce(latestCatalog);
    serviceMocks.updateAdminVideoModelDuration.mockRejectedValueOnce(
      new AuthRequestError("conflict", "Conflict", 409),
    );
    render(<VideoModelAdminPage />);
    const modelId = catalog.models[0].model_id;
    fireEvent.change(await screen.findByLabelText(`${modelId} 的单次生成时长`), {
      target: { value: "12" },
    });
    fireEvent.click(screen.getAllByRole("button", { name: "复核变更" })[0]);
    fireEvent.change(screen.getByLabelText("变更原因"), { target: { value: "冲突测试" } });
    fireEvent.click(screen.getByRole("button", { name: "保存时长" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("其他管理员已更新此模型");
    expect(serviceMocks.listAdminVideoModels).toHaveBeenCalledTimes(2);
    expect(screen.getByLabelText(`${modelId} 的单次生成时长`)).toHaveValue(11);
    expect(screen.getByText("v4")).toBeInTheDocument();
  });

  it("keeps persisted settings visible when the provider catalog refresh fails", async () => {
    serviceMocks.listAdminVideoModels.mockResolvedValue({
      ...catalog,
      catalog_refresh_status: "failed",
      catalog_error_code: "provider_model_catalog_unavailable",
      models: [catalog.models[2]],
    });
    render(<VideoModelAdminPage />);

    expect(await screen.findByText("removed/model-v1")).toBeInTheDocument();
    expect(screen.getByText(/NewAPI 目录刷新失败/)).toBeInTheDocument();
    expect(screen.getByText("provider_model_catalog_unavailable")).toBeInTheDocument();
  });

  it("deletes a catalog-missing setting after confirmation", async () => {
    render(<VideoModelAdminPage />);

    await screen.findByText("removed/model-v1");
    fireEvent.click(screen.getByRole("button", { name: "\u5220\u9664\u914d\u7f6e" }));
    const dialog = screen.getByRole("dialog", { name: "\u5220\u9664 removed/model-v1" });
    const confirm = within(dialog).getByRole("button", { name: "\u786e\u8ba4\u5220\u9664" });
    expect(confirm).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText("\u5220\u9664\u539f\u56e0"), {
      target: { value: "NewAPI \u76ee\u5f55\u5df2\u5220\u9664" },
    });
    fireEvent.click(confirm);

    await waitFor(() => expect(serviceMocks.deleteAdminVideoModelDuration).toHaveBeenCalledWith(
      "removed/model-v1",
      { expected_version: 2, reason: "NewAPI \u76ee\u5f55\u5df2\u5220\u9664" },
    ));
    expect(screen.queryByText("removed/model-v1")).not.toBeInTheDocument();
    expect(screen.getByText("removed/model-v1 \u5df2\u5220\u9664\u3002")).toBeInTheDocument();
  });
});

it("reviews a stepped range and keeps the configured maximum separate from shot timing", async () => {
  render(<VideoModelAdminPage />);
  const id = catalog.models[0].model_id;
  fireEvent.change(await screen.findByLabelText(id + " · 时长模式"), { target: { value: "flexible" } });
  for (const [label, value] of [["最短秒数", "4"], ["最长秒数", "15"], ["步长", "1"]]) {
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  }
  fireEvent.click(screen.getAllByRole("button", { name: "复核变更" })[0]);
  const dialog = within(screen.getByRole("dialog"));
  expect(dialog.getByText(/4–15/)).toBeInTheDocument();
  fireEvent.change(dialog.getByLabelText("变更原因"), { target: { value: "已验证范围" } });
  fireEvent.click(dialog.getByRole("button", { name: "保存时长" }));
  await waitFor(() => expect(serviceMocks.updateAdminVideoModelDuration).toHaveBeenCalledWith(id, {
    call_duration_seconds: 15, expected_version: 3, reason: "已验证范围",
    duration_mode: "flexible", min_duration_seconds: 4, max_duration_seconds: 15, step_duration_seconds: 1,
  }));
});

it("stores discrete image-mode capabilities without replacing the default rule", async () => {
  render(<VideoModelAdminPage />);
  const id = catalog.models[0].model_id;
  fireEvent.change(await screen.findByLabelText(id + " · 输入模式"), { target: { value: "image_to_video" } });
  fireEvent.change(screen.getByLabelText(id + " · 时长模式"), { target: { value: "supported_values" } });
  fireEvent.change(screen.getByLabelText("档位秒数，逗号分隔"), { target: { value: "10，5, 5" } });
  fireEvent.change(screen.getByLabelText("验证状态"), { target: { value: "verified" } });
  fireEvent.click(screen.getByLabelText("首帧绑定"));
  fireEvent.click(screen.getAllByRole("button", { name: "复核变更" })[0]);
  const dialog = within(screen.getByRole("dialog"));
  fireEvent.change(dialog.getByLabelText("变更原因"), { target: { value: "首帧验证" } });
  fireEvent.click(dialog.getByRole("button", { name: "保存时长" }));
  await waitFor(() => expect(serviceMocks.updateAdminVideoModelDuration).toHaveBeenCalledWith(id, {
    call_duration_seconds: 10, expected_version: 3, reason: "首帧验证",
    operation_rules: { image_to_video: expect.objectContaining({
      duration_mode: "supported_values", supported_duration_seconds: [5, 10],
      supports_start_frame: true, verification_status: "verified",
    }) },
  }));
});

it("edits the Lumen default in whole seconds from 16 to 30", async () => {
  const id = "lumen-h3-30s-stitch";
  const model = {...catalog.models[0], model_id: id, call_duration_seconds: 16, version: 1};
  serviceMocks.listAdminVideoModels.mockResolvedValueOnce({...catalog, models: [model]});
  serviceMocks.updateAdminVideoModelDuration.mockResolvedValueOnce({...model, call_duration_seconds: 20, version: 2});
  render(<VideoModelAdminPage />);
  const field = await screen.findByRole("spinbutton", {name: /lumen-h3-30s-stitch/});
  expect(field).toHaveValue(16);
  expect(screen.getByText(/720p · 渠道固定/)).toBeVisible();
  const review = screen.getByRole("button", {name: "复核变更"});
  for (const value of ["15", "16.5", "31"]) {
    fireEvent.change(field, {target: {value}});
    expect(review).toBeDisabled();
  }
  fireEvent.change(field, {target: {value: "20"}});
  fireEvent.click(review);
  const dialog = screen.getByRole("dialog", {name: "确认 " + id});
  fireEvent.change(within(dialog).getByLabelText("变更原因"), {target: {value: "调整时长"}});
  fireEvent.click(within(dialog).getByRole("button", {name: "保存时长"}));
  await waitFor(() => expect(serviceMocks.updateAdminVideoModelDuration).toHaveBeenCalledWith(
    id, {call_duration_seconds: 20, reason: "调整时长", expected_version: 1},
  ));
});
