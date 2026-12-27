import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { MemoryItemResponse } from "./api";
import {
  createNebulaFixture,
  emptyNebulaFixture,
  factDetailFixture,
  kbDetailFixture,
  userDetailFixture,
} from "./fixtures";
import { MemoryPage } from "./MemoryPage";
import styles from "./MemoryPage.module.css";

const apiMocks = vi.hoisted(() => ({
  nebula: vi.fn(),
  item: vi.fn(),
}));

vi.mock("./api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./api")>();
  return {
    ...actual,
    getMemoryNebula: apiMocks.nebula,
    getMemoryItem: apiMocks.item,
  };
});

let queryClient: QueryClient;

function LocationProbe() {
  const location = useLocation();
  return <output data-testid="location-search">{location.search}</output>;
}

function renderPage(initialEntry = "/data/memory") {
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter basename="/" initialEntries={[initialEntry]}>
        <MemoryPage />
        <LocationProbe />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

describe("MemoryPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    queryClient = new QueryClient({
      defaultOptions: {
        queries: { retry: false, staleTime: 0, gcTime: 0 },
        mutations: { retry: false },
      },
    });
    apiMocks.nebula.mockResolvedValue(createNebulaFixture());
    apiMocks.item.mockResolvedValue(factDetailFixture());
  });

  afterEach(() => {
    queryClient.clear();
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("renders a read-only sampled index and filters by type and cluster", async () => {
    const user = userEvent.setup();
    renderPage();

    expect(await screen.findByRole("heading", { name: "事实与摘要索引" })).toBeInTheDocument();
    expect(screen.getByText("记忆管理当前只读")).toBeInTheDocument();
    expect(screen.getByText(/删除会造成不可逆的信息丢失/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /编辑|删除|批量/ })).not.toBeInTheDocument();
    expect(apiMocks.nebula).toHaveBeenCalledWith(false, expect.any(AbortSignal));

    const factFilter = screen.getByRole("button", { name: /^事实 / });
    await user.click(factFilter);
    expect(factFilter).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "查看事实 101" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "查看摘要 42" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /^摘要 / }));
    expect(screen.getByRole("button", { name: "查看摘要 42" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "查看事实 101" })).not.toBeInTheDocument();

    await user.selectOptions(screen.getByRole("combobox", { name: "聚类" }), "2:5");
    const list = screen.getByRole("list", { name: "记忆抽样点" });
    expect(within(list).getAllByRole("button")).toHaveLength(1);
  });

  it("restores non-sensitive filters from the URL and keeps search terms local", async () => {
    const user = userEvent.setup();
    renderPage("/data/memory?kind=session&cluster=2%3A5");

    await screen.findByRole("heading", { name: "事实与摘要索引" });
    expect(screen.getByRole("button", { name: /^摘要 / })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("combobox", { name: "聚类" })).toHaveValue("2:5");
    expect(within(screen.getByRole("list", { name: "记忆抽样点" })).getAllByRole("button")).toHaveLength(1);

    await user.click(screen.getByRole("button", { name: /^事实 / }));
    expect(screen.getByRole("combobox", { name: "聚类" })).toHaveValue("all");
    expect(screen.getByTestId("location-search")).toHaveTextContent("?kind=fact");

    await user.type(screen.getByRole("searchbox", { name: "搜索" }), "private preview text");
    expect(screen.getByTestId("location-search")).not.toHaveTextContent("private preview text");
  });

  it("loads in pages and searches only index metadata without retaining detail previews", async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByRole("heading", { name: "事实与摘要索引" });
    const list = screen.getByRole("list", { name: "记忆抽样点" });
    expect(within(list).getAllByRole("button")).toHaveLength(20);

    await user.click(screen.getByRole("button", { name: /加载更多/ }));
    expect(within(list).getAllByRole("button")).toHaveLength(37);

    const search = screen.getByRole("searchbox", { name: "搜索" });
    await user.type(search, "115");
    expect(within(list).getAllByRole("button")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "查看事实 115" })).toBeInTheDocument();
    await user.clear(search);

    await user.click(screen.getByRole("button", { name: "查看事实 101" }));
    const dialog = await screen.findByRole("dialog", { name: "事实详情" });
    expect(within(dialog).getByText("部署前检查：确认测试通过，并保留回退路径。")).toBeInTheDocument();
    expect(apiMocks.item).toHaveBeenCalledWith("fact", "101", expect.any(AbortSignal));
    await user.click(within(dialog).getByRole("button", { name: "关闭记忆详情" }));
    expect(within(list).queryByText(/部署前检查/)).not.toBeInTheDocument();

    await user.type(search, "部署前检查");
    expect(screen.queryByRole("list", { name: "记忆抽样点" })).not.toBeInTheDocument();
    expect(screen.getByText("没有匹配的记忆")).toBeInTheDocument();
    expect(screen.queryByText(/部署前检查/)).not.toBeInTheDocument();
    expect(screen.getByTestId("location-search")).toHaveTextContent("");
    expect(sessionStorage.length).toBe(0);
  });

  it("shows messages, facts and sessions only as counts in detail metadata", async () => {
    const user = userEvent.setup();
    apiMocks.item.mockResolvedValue(userDetailFixture());
    renderPage();

    await screen.findByRole("heading", { name: "事实与摘要索引" });
    await user.click(screen.getByRole("button", { name: /^用户 / }));
    await user.click(screen.getByRole("button", { name: "查看用户 opaque-user-a" }));
    const dialog = await screen.findByRole("dialog", { name: "用户详情" });

    const messages = within(dialog).getByText("消息记录").closest("section");
    const facts = within(dialog).getByText("关联事实").closest("section");
    const sessions = within(dialog).getByText("关联会话").closest("section");
    expect(messages).not.toBeNull();
    expect(facts).not.toBeNull();
    expect(sessions).not.toBeNull();
    expect(within(messages!).getByText("12")).toBeInTheDocument();
    expect(within(facts!).getByText("1")).toBeInTheDocument();
    expect(within(sessions!).getByText("4")).toBeInTheDocument();
    expect(within(facts!).queryByText("偏好中文回复")).not.toBeInTheDocument();
    expect(facts?.querySelector("details")).toBeNull();
    expect(messages?.querySelector("details")).toBeNull();
    expect(sessions?.querySelector("details")).toBeNull();
  });

  it("renders detail text as text rather than HTML", async () => {
    const user = userEvent.setup();
    apiMocks.item.mockResolvedValue(factDetailFixture({
      content: '<img src=x onerror="window.__memoryXss=1">部署前检查',
    }));
    renderPage();

    await screen.findByRole("heading", { name: "事实与摘要索引" });
    await user.click(screen.getByRole("button", { name: "查看事实 101" }));
    const dialog = await screen.findByRole("dialog", { name: "事实详情" });

    expect(within(dialog).getByText(/部署前检查/)).toBeInTheDocument();
    expect(dialog.querySelector("img")).toBeNull();
    expect(within(dialog).queryByRole("img")).not.toBeInTheDocument();
  });

  it("aborts a stale detail request and ignores its late result", async () => {
    const user = userEvent.setup();
    const first = deferred<MemoryItemResponse>();
    const second = deferred<MemoryItemResponse>();
    let firstSignal: AbortSignal | undefined;
    apiMocks.item.mockImplementation((_kind: string, id: string, signal?: AbortSignal) => {
      if (id === "101") {
        firstSignal = signal;
        return first.promise;
      }
      return second.promise;
    });
    renderPage();

    await screen.findByRole("heading", { name: "事实与摘要索引" });
    await user.click(screen.getByRole("button", { name: "查看事实 101" }));
    const firstDialog = await screen.findByRole("dialog", { name: "事实详情" });
    await waitFor(() => expect(apiMocks.item).toHaveBeenCalledTimes(1));
    await user.click(within(firstDialog).getByRole("button", { name: "关闭记忆详情" }));
    expect(firstSignal?.aborted).toBe(true);

    await user.click(screen.getByRole("button", { name: "查看事实 102" }));
    const secondDialog = await screen.findByRole("dialog", { name: "事实详情" });
    await waitFor(() => expect(apiMocks.item).toHaveBeenCalledTimes(2));
    await act(async () => {
      second.resolve(factDetailFixture({ content: "第二条事实内容" }));
    });
    expect(await within(secondDialog).findByText("第二条事实内容")).toBeInTheDocument();

    await act(async () => {
      first.resolve(factDetailFixture({ content: "过期事实内容" }));
      await first.promise;
    });
    expect(screen.queryByText("过期事实内容")).not.toBeInTheDocument();
  });

  it("shows a safe item error and retries the detail", async () => {
    const user = userEvent.setup();
    apiMocks.item
      .mockRejectedValueOnce(new Error("sensitive item detail"))
      .mockResolvedValueOnce(factDetailFixture());
    renderPage();

    await screen.findByRole("heading", { name: "事实与摘要索引" });
    await user.click(screen.getByRole("button", { name: "查看事实 101" }));
    const dialog = await screen.findByRole("dialog", { name: "事实详情" });
    expect(within(dialog).getByText("记忆详情读取失败")).toBeInTheDocument();
    expect(within(dialog).queryByText(/sensitive item detail/)).not.toBeInTheDocument();

    await user.click(within(dialog).getByRole("button", { name: "重新读取" }));
    expect(await within(dialog).findByText("部署前检查：确认测试通过，并保留回退路径。")).toBeInTheDocument();
  });

  it("shows a safe index error and can retry with a fresh query", async () => {
    const user = userEvent.setup();
    apiMocks.nebula
      .mockRejectedValueOnce(new Error("sensitive index detail"))
      .mockResolvedValueOnce(createNebulaFixture());
    renderPage();

    expect(await screen.findByText("记忆索引读取失败")).toBeInTheDocument();
    expect(screen.queryByText(/sensitive index detail/)).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "重新读取" }));
    expect(await screen.findByRole("heading", { name: "事实与摘要索引" })).toBeInTheDocument();
    expect(apiMocks.nebula).toHaveBeenLastCalledWith(true, expect.any(AbortSignal));
  });

  it("bypasses cache only on manual refresh and keeps one cache key", async () => {
    const user = userEvent.setup();
    queryClient = new QueryClient({
      defaultOptions: {
        queries: { retry: false, staleTime: 0, gcTime: Infinity },
      },
    });
    const nebulaWithFact = (id: string, label: string) => createNebulaFixture({
      points: [[0.1, 0.2, 0.3, 0, 0, id]],
      clusters: [{ tier: 0, label, size: 1, shown: 1, x: 0.1, y: 0.2, z: 0.3 }],
    });
    apiMocks.nebula
      .mockResolvedValueOnce(nebulaWithFact("fact-initial", "初始索引"))
      .mockResolvedValueOnce(nebulaWithFact("fact-second", "第二次索引"))
      .mockResolvedValueOnce(nebulaWithFact("fact-third", "第三次索引"))
      .mockResolvedValueOnce(nebulaWithFact("fact-auto", "自动刷新索引"));
    renderPage();

    expect(await screen.findByRole("button", { name: "查看事实 fact-initial" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "刷新索引" }));
    expect(await screen.findByRole("button", { name: "查看事实 fact-second" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "刷新索引" }));
    expect(await screen.findByRole("button", { name: "查看事实 fact-third" })).toBeInTheDocument();

    expect(apiMocks.nebula.mock.calls.map(([refresh]) => refresh)).toEqual([false, true, true]);
    const nebulaKeys = queryClient
      .getQueryCache()
      .getAll()
      .map((query) => query.queryKey)
      .filter((key) => key[1] === "nebula");
    expect(nebulaKeys).toEqual([["memory", "nebula"]]);

    await act(async () => {
      await queryClient.refetchQueries({ queryKey: ["memory", "nebula"] });
    });
    expect(apiMocks.nebula).toHaveBeenLastCalledWith(false, expect.any(AbortSignal));
    expect(apiMocks.nebula.mock.calls.map(([refresh]) => refresh)).toEqual([false, true, true, false]);
  });

  it("keeps healthy index sections visible when the payload is partial", async () => {
    apiMocks.nebula.mockResolvedValue(createNebulaFixture({ errors: ["sampling: timeout"] }));
    renderPage();

    await screen.findByRole("heading", { name: "事实与摘要索引" });
    expect(screen.getByText("部分记忆数据不可用")).toBeInTheDocument();
    expect(screen.getByText("sampling: timeout")).toBeInTheDocument();
    expect(within(screen.getByRole("list", { name: "记忆抽样点" })).getAllByRole("button")).toHaveLength(20);
  });

  it("accepts an index payload without errors", async () => {
    apiMocks.nebula.mockResolvedValue(createNebulaFixture({ errors: undefined }));
    renderPage();

    await screen.findByRole("heading", { name: "事实与摘要索引" });
    expect(screen.queryByText("部分记忆数据不可用")).not.toBeInTheDocument();
  });

  it("distinguishes an empty index from an empty filter result", async () => {
    const user = userEvent.setup();
    apiMocks.nebula.mockResolvedValueOnce(emptyNebulaFixture());
    const first = renderPage();
    expect(await screen.findByText("暂无可展示的记忆抽样")).toBeInTheDocument();
    first.unmount();

    apiMocks.nebula.mockResolvedValueOnce(createNebulaFixture());
    renderPage();
    await screen.findByRole("heading", { name: "事实与摘要索引" });
    await user.type(screen.getByRole("searchbox", { name: "搜索" }), "no-such-memory");
    expect(screen.getByText("没有匹配的记忆")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "清除筛选" }));
    expect(within(screen.getByRole("list", { name: "记忆抽样点" })).getAllByRole("button")).toHaveLength(20);
  });

  it("labels timeline points with their session cluster and unique accessible names", async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByRole("heading", { name: "事实与摘要索引" });
    await user.click(screen.getByRole("button", { name: /^时间轨道 / }));
    const list = screen.getByRole("list", { name: "记忆抽样点" });
    const buttons = within(list).getAllByRole("button");
    expect(buttons).toHaveLength(6);
    const names = buttons.map((button) => button.getAttribute("aria-label"));
    expect(new Set(names).size).toBe(buttons.length);
    expect(names).toContain("查看时间轨道 会话 #42 第 1 点");
    expect(names).toContain("查看时间轨道 会话 #42 第 3 点");
    expect(names).toContain("查看时间轨道 会话 #44 第 2 点");
    expect(within(list).queryByText(/时间轨道聚类/)).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "查看时间轨道 会话 #42 第 1 点" }));
    const dialog = await screen.findByRole("dialog", { name: "时间轨道详情" });
    expect(within(dialog).getByText("时间轨道是布局索引")).toBeInTheDocument();
    expect(apiMocks.item).not.toHaveBeenCalled();
  });

  it("renders the knowledge source id in item details", async () => {
    const user = userEvent.setup();
    apiMocks.item.mockResolvedValue(kbDetailFixture());
    renderPage();

    await screen.findByRole("heading", { name: "事实与摘要索引" });
    await user.click(screen.getByRole("button", { name: /^知识 / }));
    await user.click(screen.getByRole("button", { name: "查看知识 201" }));
    const dialog = await screen.findByRole("dialog", { name: "知识详情" });
    expect(within(dialog).getByText("来源编号")).toBeInTheDocument();
    expect(within(dialog).getByText("1")).toBeInTheDocument();
    expect(within(dialog).getByText("知识库片段：发布前先确认回退路径。")).toBeInTheDocument();
  });

  it("waits for visibility and never starts a polling interval", async () => {
    vi.useFakeTimers();
    const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    renderPage();

    expect(screen.getByText(/正在读取记忆索引/)).toBeInTheDocument();
    expect(apiMocks.nebula).not.toHaveBeenCalled();

    visibility.mockReturnValue("visible");
    await act(async () => {
      fireEvent(document, new Event("visibilitychange"));
      await Promise.resolve();
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(apiMocks.nebula).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("heading", { name: "事实与摘要索引" })).toBeInTheDocument();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(120_000);
    });
    expect(apiMocks.nebula).toHaveBeenCalledTimes(1);
  });

  it("keeps narrow-screen controls semantically named", async () => {
    Object.defineProperty(window, "innerWidth", { value: 360, configurable: true });
    renderPage();

    await screen.findByRole("heading", { name: "事实与摘要索引" });
    for (const button of screen.getAllByRole("button")) {
      expect(button).toHaveAccessibleName();
    }
    expect(screen.getByRole("searchbox", { name: "搜索" })).toHaveClass(styles.searchInput);
    expect(screen.getByRole("combobox", { name: "聚类" })).toHaveClass(styles.clusterSelect);
    expect(screen.getByRole("list", { name: "记忆抽样点" })).toHaveClass(styles.pointList);
  });
});
