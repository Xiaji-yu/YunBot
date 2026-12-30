import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ToastProvider } from "../../components/Toast";
import { ApiError } from "../../lib/api/client";
import type { SettingsPayload } from "../../lib/api/types";
import { SpeechPage } from "./SpeechPage";
import { speechSettingsFixture } from "./fixtures";

const mocks = vi.hoisted(() => ({
  settings: vi.fn(),
  preview: vi.fn(),
  write: vi.fn(),
}));

vi.mock("../settings/queries", () => ({
  useSettingsQuery: mocks.settings,
  usePreviewSetting: mocks.preview,
  useWriteSetting: mocks.write,
}));

function page() {
  return (
    <ToastProvider>
      <MemoryRouter basename="/" initialEntries={["/settings/speech"]}>
        <SpeechPage />
      </MemoryRouter>
    </ToastProvider>
  );
}

function renderPage() {
  return render(page());
}

function settingsResult(data: SettingsPayload | undefined = speechSettingsFixture(), overrides: Record<string, unknown> = {}) {
  return {
    data,
    isPending: false,
    isError: false,
    isFetching: false,
    error: null,
    refetch: vi.fn(),
    ...overrides,
  };
}

describe("speech page", () => {
  let writeMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    vi.clearAllMocks();
    writeMock = vi.fn();
    mocks.settings.mockReturnValue(settingsResult());
    mocks.preview.mockReturnValue({ mutateAsync: vi.fn(), isPending: false });
    mocks.write.mockReturnValue({ mutateAsync: writeMock, isPending: false });
  });

  it("renders TTS readiness and redacts endpoint and key values", () => {
    renderPage();

    expect(mocks.settings).toHaveBeenCalledWith(15_000);
    expect(screen.getByRole("link", { name: "语音合成配置" })).toHaveAttribute(
      "href",
      "/settings?cluster=tts",
    );
    expect(screen.getByRole("region", { name: "运行状态" })).toHaveTextContent("READY");
    expect(screen.getByRole("region", { name: "运行状态" })).toHaveTextContent("35%");
    expect(screen.getByRole("button", { name: /TTS 端点/ })).toHaveTextContent("已设置（值不回显）");
    expect(screen.getByRole("button", { name: /TTS key/ })).toHaveTextContent("已设置（值不回显）");
    expect(screen.queryByText(/https?:\/\//)).not.toBeInTheDocument();
    expect(screen.queryByText(/sk-/)).not.toBeInTheDocument();
    expect(screen.getByText("发送结果不确定时本轮熔断，绝不自动补发。")).toBeInTheDocument();
  });

  it("uses the settings two-step write contract with the item revision", async () => {
    writeMock
      .mockResolvedValueOnce({
        need_confirm: true,
        confirm_token: "speech-confirm-token",
        confirm_nonce: "speech-confirm-nonce",
        expires_in: 300,
        key: "AGENT_TTS_VOICE_PROBABILITY",
        scope: "env",
        effective: "live",
        secret: false,
        clear: false,
        warning: "",
        old: "35",
        new: "65",
      })
      .mockResolvedValueOnce({
        ok: true,
        key: "AGENT_TTS_VOICE_PROBABILITY",
        scope: "env",
        old: "35",
        new: "65",
        effective: "live",
        backup: "before.env",
        rev: "rev-tts-probability-2",
      });
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: /语音回复概率/ }));
    const editor = screen.getByRole("dialog", { name: "语音回复概率" });
    const input = within(editor).getByLabelText("新值");
    await user.clear(input);
    await user.type(input, "65");
    await user.click(within(editor).getByRole("button", { name: "保存修改" }));

    expect(writeMock).toHaveBeenNthCalledWith(1, {
      key: "AGENT_TTS_VOICE_PROBABILITY",
      value: "65",
      clear: false,
      base_rev: "rev-tts-probability-1",
    });
    const confirmation = await screen.findByRole("dialog", { name: "确认写入配置" });
    await user.click(within(confirmation).getByRole("button", { name: "确认写入" }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "语音回复概率" })).not.toBeInTheDocument();
    });
    expect(writeMock).toHaveBeenNthCalledWith(2, {
      key: "AGENT_TTS_VOICE_PROBABILITY",
      value: "65",
      clear: false,
      base_rev: "rev-tts-probability-1",
      confirm_token: "speech-confirm-token",
      confirm_nonce: "speech-confirm-nonce",
    });
  });

  it("keeps partial unavailable states visible without hiding healthy sections", () => {
    mocks.settings.mockReturnValue(settingsResult(speechSettingsFixture({
      tts: {},
      clusters: [],
      errors: ["tts: unavailable"],
    })));
    renderPage();

    expect(screen.getByRole("status")).toHaveTextContent("tts: unavailable");
    expect(screen.getByText("TTS 状态不可用")).toBeInTheDocument();
    expect(screen.getByText("语音配置不可用")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "语音" })).toBeInTheDocument();
  });

  it("shows loading and retryable error states", () => {
    mocks.settings.mockReturnValue(settingsResult(undefined, {
      data: undefined,
      isPending: true,
    }));
    const { unmount } = renderPage();
    expect(screen.getByLabelText("正在读取语音配置…")).toBeInTheDocument();

    unmount();
    const refetch = vi.fn();
    mocks.settings.mockReturnValue(settingsResult(undefined, {
      data: undefined,
      isPending: false,
      isError: true,
      error: new ApiError(409, "env_file_missing"),
      refetch,
    }));
    renderPage();
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("语音配置读取失败");
    expect(alert).toHaveTextContent("挂载 .env");
    expect(alert).toHaveTextContent("AGENT_ENV_FILE");
    expect(alert).not.toHaveTextContent("env_file_missing");
    expect(screen.getByRole("button", { name: "重新读取" })).toBeEnabled();
    expect(refetch).not.toHaveBeenCalled();
  });

  it("maps env_file_missing readonly banner to actionable instructions without raw code", () => {
    mocks.settings.mockReturnValue(settingsResult(speechSettingsFixture({
      env_write: { writable: false, reason: "env_file_missing", scope: "env", path: ".env" },
    })));
    renderPage();

    const banner = screen.getByText("环境设置只读").closest('[role="status"]');
    expect(banner).toHaveTextContent("挂载 .env");
    expect(banner).toHaveTextContent("AGENT_ENV_FILE");
    expect(banner).toHaveTextContent("config.yaml");
    expect(banner).toHaveTextContent("Provider");
    expect(banner).not.toHaveTextContent("env_file_missing");
  });

  it("renders a fallback when the clusters section is null", () => {
    mocks.settings.mockReturnValue(settingsResult(speechSettingsFixture({
      clusters: null,
      errors: ["clusters: unavailable"],
    })));
    renderPage();

    expect(screen.getByRole("status")).toHaveTextContent("clusters: unavailable");
    expect(screen.getByText("语音配置不可用")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "语音" })).toBeInTheDocument();
  });

  it("requires both global and item write permission", async () => {
    const user = userEvent.setup();
    mocks.settings.mockReturnValue(settingsResult(speechSettingsFixture({ write_enabled: false })));
    const view = renderPage();

    await user.click(screen.getByRole("button", { name: /语音回复概率/ }));
    const editor = screen.getByRole("dialog", { name: "语音回复概率" });
    expect(within(editor).getByText("当前部署未开启配置写面，只能查看。")).toBeInTheDocument();
    expect(within(editor).getByLabelText("新值")).toBeDisabled();
    expect(within(editor).getByRole("button", { name: "预览变更" })).toBeDisabled();
    expect(within(editor).getByRole("button", { name: "保存修改" })).toBeDisabled();

    view.unmount();
    const current = speechSettingsFixture();
    mocks.settings.mockReturnValue(settingsResult(speechSettingsFixture({
      clusters: current.clusters?.map((entry) => ({
        ...entry,
        items: entry.items.map((item) => item.key === "AGENT_TTS_VOICE"
          ? { ...item, writable: false }
          : item),
      })) ?? null,
    })));
    renderPage();
    await user.click(screen.getByRole("button", { name: /TTS 音色/ }));
    const readOnlyEditor = screen.getByRole("dialog", { name: "TTS 音色" });
    expect(within(readOnlyEditor).getByText("该项当前不可写，可查看来源与默认值。")).toBeInTheDocument();
    expect(within(readOnlyEditor).getByLabelText("新值")).toBeDisabled();
    expect(within(readOnlyEditor).getByRole("button", { name: "保存修改" })).toBeDisabled();
  });

  it("normalizes env boolean 1/0 for the TTS switch", async () => {
    const user = userEvent.setup();
    renderPage();
    expect(screen.getByRole("button", { name: /TTS 开关/ })).toHaveTextContent("开启");
    await user.click(screen.getByRole("button", { name: /^TTS 开关/ }));
    const editor = screen.getByRole("dialog", { name: "TTS 开关" });
    const checkbox = within(editor).getByRole("checkbox", { checked: true });
    expect(checkbox).toBeChecked();
    expect(checkbox.closest("label")).toHaveTextContent("开启");
  });

  it("locks non-gate items while the TTS cluster gate is off", async () => {
    const user = userEvent.setup();
    const base = speechSettingsFixture();
    mocks.settings.mockReturnValue(settingsResult(speechSettingsFixture({
      clusters: base.clusters?.map((entry) => ({
        ...entry,
        gate_value: false,
        enabled: false,
      })) ?? null,
    })));
    renderPage();

    expect(screen.getByText("TTS 功能簇当前已关闭")).toBeInTheDocument();
    const probability = screen.getByRole("button", { name: /语音回复概率/ });
    expect(probability).toHaveTextContent("需先启用 TTS 开关");
    const gate = screen.getByRole("button", { name: /^TTS 开关/ });
    expect(gate).toHaveTextContent("可写");

    await user.click(probability);
    const lockedEditor = screen.getByRole("dialog", { name: "语音回复概率" });
    expect(within(lockedEditor).getByText("功能簇当前关闭")).toBeInTheDocument();
    expect(within(lockedEditor).getByText(/请先启用 TTS 开关/)).toBeInTheDocument();
    expect(within(lockedEditor).getByLabelText("新值")).toBeDisabled();
    expect(within(lockedEditor).getByRole("button", { name: "预览变更" })).toBeDisabled();
    expect(within(lockedEditor).getByRole("button", { name: "保存修改" })).toBeDisabled();
    await user.click(within(lockedEditor).getByRole("button", { name: "关闭设置编辑器" }));

    await user.click(gate);
    const gateEditor = screen.getByRole("dialog", { name: "TTS 开关" });
    expect(within(gateEditor).getByRole("checkbox", { checked: true })).toBeEnabled();
    expect(within(gateEditor).getByRole("button", { name: "保存修改" })).toBeDisabled();
  });

  it("matches the writable TTS schema policy and explains endpoint change risk", () => {
    renderPage();
    expect(screen.getByRole("button", { name: /TTS 端点/ })).toHaveTextContent("可写");
    expect(screen.getByRole("button", { name: /TTS key/ })).toHaveTextContent("可写");
    expect(screen.getByText(/已有端点或 key 时更换端点需经 SSH 成对修改/)).toBeInTheDocument();
    expect(screen.queryByText(/端点与 key 当前为只读/)).not.toBeInTheDocument();
  });

  it("keeps the speech draft when polling fails with cached data", async () => {
    const user = userEvent.setup();
    const view = renderPage();
    await user.click(screen.getByRole("button", { name: /语音回复概率/ }));
    const editor = screen.getByRole("dialog", { name: "语音回复概率" });
    const input = within(editor).getByLabelText("新值");
    await user.clear(input);
    await user.type(input, "65");

    mocks.settings.mockReturnValue(settingsResult(speechSettingsFixture(), {
      isError: true,
      error: new Error("offline"),
    }));
    view.rerender(page());
    expect(screen.getByText("自动刷新失败，当前显示上次成功读取的数据。")).toBeInTheDocument();
    expect(screen.queryByText("语音配置读取失败")).not.toBeInTheDocument();
    expect(within(editor).getByLabelText("新值")).toHaveValue("65");
  });

  it("locks editing while preview is pending and prevents duplicate preview", async () => {
    const user = userEvent.setup();
    const previewMock = vi.fn(() => new Promise(() => undefined));
    mocks.preview.mockReturnValue({ mutateAsync: previewMock, isPending: false });
    renderPage();
    await user.click(screen.getByRole("button", { name: /语音回复概率/ }));
    const editor = screen.getByRole("dialog", { name: "语音回复概率" });
    const input = within(editor).getByLabelText("新值");
    await user.clear(input);
    await user.type(input, "65");
    await user.click(within(editor).getByRole("button", { name: "预览变更" }));
    expect(previewMock).toHaveBeenCalledTimes(1);
    expect(input).toBeDisabled();
    expect(within(editor).getByRole("button", { name: /预览变更/ })).toBeDisabled();
    expect(within(editor).getByRole("button", { name: /保存修改/ })).toBeDisabled();
    expect(within(editor).getByRole("button", { name: "关闭设置编辑器" })).toBeDisabled();
  });

  it("blocks confirming an old speech draft after polling exposes a new revision", async () => {
    writeMock.mockResolvedValueOnce({
      need_confirm: true,
      confirm_token: "speech-stale-token",
      confirm_nonce: "speech-stale-nonce",
      expires_in: 300,
      key: "AGENT_TTS_VOICE_PROBABILITY",
      scope: "env",
      effective: "live",
      secret: false,
      clear: false,
      warning: "",
      old: "35",
      new: "65",
    });
    const user = userEvent.setup();
    const view = renderPage();

    await user.click(screen.getByRole("button", { name: /语音回复概率/ }));
    const editor = screen.getByRole("dialog", { name: "语音回复概率" });
    const input = within(editor).getByLabelText("新值");
    await user.clear(input);
    await user.type(input, "65");
    await user.click(within(editor).getByRole("button", { name: "保存修改" }));
    const confirmation = await screen.findByRole("dialog", { name: "确认写入配置" });

    const current = speechSettingsFixture();
    const updated = speechSettingsFixture({
      clusters: current.clusters?.map((entry) => ({
        ...entry,
        items: entry.items.map((item) => item.key === "AGENT_TTS_VOICE_PROBABILITY"
          ? { ...item, value: "65", rev: "rev-tts-probability-2" }
          : item),
      })) ?? null,
    });
    mocks.settings.mockReturnValue(settingsResult(updated));
    view.rerender(page());

    expect(within(editor).getByLabelText("新值")).toHaveValue("65");
    const beforeUnload = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(beforeUnload);
    expect(beforeUnload.defaultPrevented).toBe(true);
    expect(within(confirmation).getByText(/配置数据已变化/)).toBeInTheDocument();
    expect(within(confirmation).getByText(/请取消并刷新后重新编辑/)).toBeInTheDocument();
    await user.click(within(confirmation).getByRole("button", { name: "确认写入" }));

    expect(writeMock).toHaveBeenCalledTimes(1);
    expect(within(confirmation).getByText("配置数据已变化，请取消并刷新后重新编辑。")).toBeInTheDocument();
  });
});
