import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { downloadLogFile, saveLogFileToDisk, supportsLogFileStreaming } from "./api";
import {
  createLogFilesFixture,
  createLogLine,
  createLogWindowFixture,
  logFilesFixture,
} from "./fixtures";
import { LogsPage } from "./LogsPage";
import { useLogFeed, useLogFilesQuery } from "./queries";
import type { LogFeedMeta, LogLine } from "./types";

vi.mock("./queries", () => ({
  useLogFilesQuery: vi.fn(),
  useLogFeed: vi.fn(),
}));

vi.mock("./api", () => ({
  downloadLogFile: vi.fn(),
  saveLogFileToDisk: vi.fn(),
  supportsLogFileStreaming: vi.fn(() => false),
}));

const filesRefetch = vi.fn();
const feedRefresh = vi.fn();

const defaultMeta: LogFeedMeta = {
  file: "agent.log",
  generatedAt: 1798243200,
  size: 182340,
  startOffset: 161956,
  endOffset: 182340,
  returned: 3,
  reset: false,
  truncated: false,
};

function mockFiles(
  data: ReturnType<typeof createLogFilesFixture> | undefined = logFilesFixture,
  overrides: Record<string, unknown> = {},
) {
  vi.mocked(useLogFilesQuery).mockReturnValue({
    data,
    isPending: data === undefined,
    isSuccess: data !== undefined,
    isError: false,
    error: null,
    isFetching: false,
    refetch: filesRefetch,
    ...overrides,
  } as unknown as ReturnType<typeof useLogFilesQuery>);
}

function withLineIds(lines: LogLine[]) {
  return lines.map((line, index) => ({ ...line, id: `fixture-${index}` }));
}

function mockFeed(overrides: Record<string, unknown> = {}) {
  const fixture = createLogWindowFixture();
  const nextOverrides = { ...overrides };
  if (Array.isArray(nextOverrides.lines)) {
    nextOverrides.lines = withLineIds(nextOverrides.lines as LogLine[]);
  }
  vi.mocked(useLogFeed).mockReturnValue({
    lines: withLineIds(fixture.lines),
    meta: defaultMeta,
    errors: [],
    error: null,
    hasLoaded: true,
    isInitialLoading: false,
    isFetching: false,
    isVisible: true,
    refresh: feedRefresh,
    ...nextOverrides,
  } as unknown as ReturnType<typeof useLogFeed>);
}

function LocationProbe() {
  const location = useLocation();
  return <output data-testid="location">{location.pathname}{location.search}</output>;
}

function renderPage(initial = "/agent-web/beta/system/logs") {
  return render(
    <MemoryRouter basename="/agent-web/beta" initialEntries={[initial]}>
      <LogsPage />
      <LocationProbe />
    </MemoryRouter>,
  );
}

function lastFeedOptions() {
  const calls = vi.mocked(useLogFeed).mock.calls;
  return calls[calls.length - 1]?.[0];
}

describe("LogsPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(supportsLogFileStreaming).mockReturnValue(false);
    mockFiles();
    mockFeed();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders filters, metadata, partial errors, reset notice and log lines as text", () => {
    const dangerousMessage = '<img src=x onerror="window.__xss = true"> <script>alert(1)</script>';
    mockFeed({
      lines: [
        createLogLine({ msg: "server started" }),
        createLogLine({ level: "ERROR", logger: "agentcore.delivery", msg: dangerousMessage }),
      ],
      meta: { ...defaultMeta, returned: 2, reset: true, truncated: true },
      errors: ["tail: partial"],
    });

    const { container } = renderPage();

    expect(screen.getByRole("heading", { name: "日志" })).toBeInTheDocument();
    expect(screen.getByText(/日志未脱敏/)).toBeInTheDocument();
    expect(screen.getByLabelText("日志文件")).toHaveValue("agent.log");
    expect(screen.getByLabelText("级别筛选")).toHaveValue("");
    expect(screen.getByLabelText("读取窗口")).toHaveValue("65536");
    expect(screen.getByLabelText("模块前缀")).toHaveValue("");
    expect(screen.getByLabelText("原文筛选")).toHaveValue("");
    expect(screen.getByLabelText("自动刷新（每 3 秒）")).not.toBeChecked();
    expect(screen.getByText("仅尾部窗口")).toBeInTheDocument();
    expect(screen.getByText("游标失效，已回到日志尾部")).toBeInTheDocument();
    expect(screen.getByText(/文件已轮转或被截断/)).toBeInTheDocument();
    expect(screen.getByText("部分日志读取失败")).toBeInTheDocument();
    expect(screen.getByText("tail: partial")).toBeInTheDocument();
    expect(screen.getByText("server started")).toBeInTheDocument();

    const list = screen.getByRole("list", { name: "日志行" });
    const items = within(list).getAllByRole("listitem");
    expect(items).toHaveLength(2);
    expect(items[1]).toHaveAttribute("data-level", "ERROR");
    expect(within(items[1]).getByText("agentcore.delivery")).toBeInTheDocument();
    expect(within(items[1]).getByText(dangerousMessage)).toBeInTheDocument();
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("script")).toBeNull();
    expect((window as unknown as { __xss?: boolean }).__xss).toBeUndefined();
  });

  it("shows a dash for 本次返回 when backend omits the optional returned count", () => {
    mockFeed({ meta: { ...defaultMeta, returned: undefined } });
    renderPage();

    expect(screen.getByText("本次返回").parentElement).toHaveTextContent("— 行");
    expect(screen.getByText("已载入").parentElement).toHaveTextContent("3 行");
  });

  it("caps rendered log rows at 3000 even if a stale client state contains more", () => {
    mockFeed({
      lines: Array.from({ length: 3001 }, (_, index) =>
        createLogLine({ msg: `line-${index}` }),
      ),
    });
    const { container } = renderPage();

    expect(container.querySelectorAll('ol[aria-label="日志行"] > li')).toHaveLength(3000);
  }, 10_000);

  it("surfaces partial errors returned with a successful file-list response", () => {
    mockFiles(createLogFilesFixture({ errors: ["stat: PermissionError"] }));
    renderPage();

    expect(screen.getByText("部分日志文件读取失败")).toBeInTheDocument();
    expect(screen.getByText("stat: PermissionError")).toBeInTheDocument();
  });

  it("restores only non-sensitive state from the URL and strips legacy sensitive params", async () => {
    mockFeed({ isVisible: false });
    renderPage(
      "/agent-web/beta/system/logs?file=agent.log.2026-12-25&level=ERROR&module=agentcore&grep=boom&bytes=131072&auto=1",
    );

    expect(screen.getByLabelText("日志文件")).toHaveValue("agent.log.2026-12-25");
    expect(screen.getByLabelText("级别筛选")).toHaveValue("ERROR");
    expect(screen.getByLabelText("模块前缀")).toHaveValue("");
    expect(screen.getByLabelText("原文筛选")).toHaveValue("");
    expect(screen.getByLabelText("读取窗口")).toHaveValue("131072");
    expect(screen.getByLabelText("自动刷新（每 3 秒）")).toBeChecked();
    expect(screen.getByText("页面隐藏，自动刷新已暂停")).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByTestId("location")).not.toHaveTextContent("module=");
      expect(screen.getByTestId("location")).not.toHaveTextContent("grep=");
    });
    expect(lastFeedOptions()).toEqual({
      file: "agent.log.2026-12-25",
      level: "ERROR",
      module: undefined,
      grep: undefined,
      bytes: 131072,
      autoRefresh: true,
    });
  });

  it("updates the URL and feed options for filters, auto refresh and reset", async () => {
    const user = userEvent.setup();
    renderPage();

    await user.selectOptions(screen.getByLabelText("级别筛选"), "WARNING");
    expect(screen.getByTestId("location")).toHaveTextContent("level=WARNING");
    expect(lastFeedOptions()).toMatchObject({ level: "WARNING" });

    await user.selectOptions(screen.getByLabelText("读取窗口"), "262144");
    expect(screen.getByTestId("location")).toHaveTextContent("bytes=262144");
    expect(lastFeedOptions()).toMatchObject({ bytes: 262144 });

    await user.click(screen.getByLabelText("自动刷新（每 3 秒）"));
    expect(screen.getByTestId("location")).toHaveTextContent("auto=1");
    expect(lastFeedOptions()).toMatchObject({ autoRefresh: true });
    expect(screen.getByText("自动刷新已开启")).toBeInTheDocument();

    await user.selectOptions(screen.getByLabelText("日志文件"), "agent.log.2026-12-25");
    expect(screen.getByTestId("location")).toHaveTextContent(
      "file=agent.log.2026-12-25",
    );
    expect(lastFeedOptions()).toMatchObject({ file: "agent.log.2026-12-25" });

    await user.type(screen.getByLabelText("模块前缀"), "  agentcore.llm  ");
    await user.type(screen.getByLabelText("原文筛选"), "  timeout  ");
    await user.click(screen.getByRole("button", { name: "应用筛选" }));

    expect(screen.getByTestId("location")).not.toHaveTextContent("module=");
    expect(screen.getByTestId("location")).not.toHaveTextContent("grep=");
    expect(lastFeedOptions()).toMatchObject({
      module: "agentcore.llm",
      grep: "timeout",
    });

    await user.click(screen.getByRole("button", { name: "清除筛选" }));
    const location = screen.getByTestId("location").textContent ?? "";
    expect(location).not.toContain("file=");
    expect(location).not.toContain("level=");
    expect(location).not.toContain("module=");
    expect(location).not.toContain("grep=");
    expect(location).not.toContain("bytes=");
    expect(location).toContain("auto=1");
    expect(screen.getByLabelText("模块前缀")).toHaveValue("");
    expect(screen.getByLabelText("原文筛选")).toHaveValue("");
    expect(lastFeedOptions()).toMatchObject({
      file: "agent.log",
      level: undefined,
      module: undefined,
      grep: undefined,
      bytes: 65536,
      autoRefresh: true,
    });
  });

  it("pins the latest log and enables continuous refresh", async () => {
    const user = userEvent.setup();
    renderPage();

    const pin = screen.getByLabelText("固定最新");
    expect(pin).not.toBeChecked();
    expect(screen.getByText("自动刷新已关闭")).toBeInTheDocument();

    await user.click(pin);
    expect(screen.getByTestId("location")).toHaveTextContent("pin=1");
    expect(screen.getByTestId("location")).toHaveTextContent("auto=1");
    expect(lastFeedOptions()).toMatchObject({ autoRefresh: true });
    expect(screen.getByText("固定最新 · 持续刷新中")).toBeInTheDocument();
    expect(screen.getByText("持续刷新中，自动跟随最新日志")).toBeInTheDocument();

    await user.click(screen.getByLabelText("自动刷新（每 3 秒）"));
    expect(screen.getByTestId("location")).not.toHaveTextContent("pin=1");
    expect(screen.getByTestId("location")).not.toHaveTextContent("auto=1");
    expect(lastFeedOptions()).toMatchObject({ autoRefresh: false });
    expect(screen.getByText("自动刷新已关闭")).toBeInTheDocument();
  });

  it("keeps the filter form instance and input focus when applying sensitive filters", async () => {
    const user = userEvent.setup();
    renderPage();
    const form = screen.getByRole("button", { name: "应用筛选" }).closest("form");
    const grep = screen.getByLabelText("原文筛选");

    await user.type(grep, "private timeout");
    grep.focus();
    await user.keyboard("{Enter}");

    expect(screen.getByRole("button", { name: "应用筛选" }).closest("form")).toBe(form);
    expect(screen.getByLabelText("原文筛选")).toBe(grep);
    expect(grep).toHaveFocus();
    expect(grep).toHaveValue("private timeout");
    expect(lastFeedOptions()).toMatchObject({ grep: "private timeout" });
    expect(screen.getByTestId("location")).not.toHaveTextContent("grep=");
  });

  it("rejects grep input longer than 100 characters", () => {
    renderPage();
    const grepInput = screen.getByLabelText("原文筛选");
    expect(grepInput).toHaveAttribute("maxLength", "100");

    fireEvent.change(grepInput, { target: { value: "x".repeat(101) } });
    fireEvent.submit(grepInput.closest("form") as HTMLFormElement);

    expect(screen.getByText("筛选参数有误")).toBeInTheDocument();
    expect(screen.getByText("原文筛选最多 100 个字符。")).toBeInTheDocument();
    expect(screen.getByTestId("location")).not.toHaveTextContent("grep=");
  });

  it("shows loading, initial error with retry, stale error and empty-window states", async () => {
    const user = userEvent.setup();

    mockFeed({
      lines: [],
      meta: null,
      hasLoaded: false,
      isInitialLoading: true,
      isFetching: true,
    });
    const loadingView = renderPage();
    expect(screen.getByText(/正在读取日志/)).toBeInTheDocument();
    loadingView.unmount();

    mockFeed({
      lines: [],
      meta: null,
      hasLoaded: false,
      isInitialLoading: false,
      error: new Error("日志服务不可用"),
    });
    const errorView = renderPage();
    expect(screen.getByText("日志读取失败")).toBeInTheDocument();
    expect(screen.getByText("日志服务不可用")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "重新读取" }));
    expect(feedRefresh).toHaveBeenCalledTimes(1);
    errorView.unmount();

    mockFeed({ error: new Error("自动刷新超时") });
    const staleView = renderPage();
    expect(screen.getByText("日志刷新失败")).toBeInTheDocument();
    expect(screen.getByText(/当前显示上次成功读取的日志：自动刷新超时/)).toBeInTheDocument();
    expect(screen.getByText("server started")).toBeInTheDocument();
    staleView.unmount();

    mockFeed({ lines: [], meta: { ...defaultMeta, returned: 0 }, errors: [] });
    renderPage();
    expect(screen.getByText("窗口内没有匹配的日志行")).toBeInTheDocument();
  });

  it("handles file-list partial errors, empty file lists and refresh actions", async () => {
    const user = userEvent.setup();

    mockFiles(logFilesFixture, {
      isError: true,
      error: new Error("列表接口失败"),
    });
    const partialView = renderPage();
    expect(screen.getByText("日志文件列表读取失败")).toBeInTheDocument();
    expect(screen.getByText(/列表接口失败/)).toBeInTheDocument();
    expect(screen.getByText("server started")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "刷新日志" }));
    expect(feedRefresh).toHaveBeenCalledTimes(1);
    expect(filesRefetch).toHaveBeenCalledTimes(1);
    partialView.unmount();
    filesRefetch.mockClear();

    mockFiles(createLogFilesFixture({ files: [] }));
    const emptyView = renderPage();
    expect(screen.getByText("暂无日志文件")).toBeInTheDocument();
    expect(screen.queryByRole("list", { name: "日志行" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "重新读取文件列表" }));
    expect(filesRefetch).toHaveBeenCalledTimes(1);
    emptyView.unmount();
  });

  it("warns about large downloads and blocks files above the 200 MiB limit", async () => {
    const user = userEvent.setup();
    const maxBytes = 200 * 1024 * 1024;
    mockFiles(createLogFilesFixture({
      files: [{ name: "agent.log", size: 20 * 1024 * 1024, mtime: 1798243190, current: true }],
    }));
    const warningView = renderPage();
    expect(screen.getByText(/当前文件大小为 20.00 MiB/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "下载日志" })).toBeEnabled();
    warningView.unmount();

    mockFiles(createLogFilesFixture({
      files: [{ name: "agent.log", size: maxBytes + 1, mtime: 1798243190, current: true }],
    }));
    renderPage();

    expect(screen.getByText(/日志文件超过 200 MiB 下载上限/)).toBeInTheDocument();
    const download = screen.getByRole("button", { name: "下载日志" });
    expect(download).toBeDisabled();
    await user.click(download);
    expect(downloadLogFile).not.toHaveBeenCalled();
  });

  it("downloads logs with an anchor and reports download failures", async () => {
    const user = userEvent.setup();
    const blob = new Blob(["log content"], { type: "text/plain" });
    vi.mocked(downloadLogFile).mockResolvedValueOnce(blob);
    const createObjectURL = vi.fn(() => "blob:log-download");
    const revokeObjectURL = vi.fn();
    Object.defineProperty(URL, "createObjectURL", {
      configurable: true,
      value: createObjectURL,
    });
    Object.defineProperty(URL, "revokeObjectURL", {
      configurable: true,
      value: revokeObjectURL,
    });
    let clickedDownload = "";
    const clickSpy = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(function (this: HTMLAnchorElement) {
        clickedDownload = this.download;
      });

    renderPage();
    await user.click(screen.getByRole("button", { name: "下载日志" }));

    await waitFor(() => {
      expect(screen.getByText("下载已开始")).toBeInTheDocument();
    });
    expect(downloadLogFile).toHaveBeenCalledWith("agent.log", expect.any(AbortSignal));
    expect(createObjectURL).toHaveBeenCalledWith(blob);
    expect(clickSpy).toHaveBeenCalledTimes(1);
    expect(clickedDownload).toBe("agent.log");
    expect(screen.getByText(/已开始下载 agent.log/)).toBeInTheDocument();
    await waitFor(() => {
      expect(revokeObjectURL).toHaveBeenCalledWith("blob:log-download");
    });

    vi.mocked(downloadLogFile).mockRejectedValueOnce(new Error("日志文件不存在"));
    await user.click(screen.getByRole("button", { name: "下载日志" }));
    await waitFor(() => {
      expect(screen.getByText("日志下载失败")).toBeInTheDocument();
    });
    expect(screen.getByText("日志文件不存在")).toBeInTheDocument();
  });

  it("streams large logs to disk when the browser supports a file picker", async () => {
    const user = userEvent.setup();
    vi.mocked(supportsLogFileStreaming).mockReturnValue(true);
    vi.mocked(saveLogFileToDisk).mockResolvedValueOnce("agent.log");
    renderPage();

    await user.click(screen.getByRole("button", { name: "下载日志" }));

    await waitFor(() => {
      expect(screen.getByText("下载已开始")).toBeInTheDocument();
    });
    expect(saveLogFileToDisk).toHaveBeenCalledWith("agent.log", expect.any(AbortSignal));
    expect(downloadLogFile).not.toHaveBeenCalled();
    expect(screen.getByText(/已流式保存 agent.log/)).toBeInTheDocument();
  });
});
