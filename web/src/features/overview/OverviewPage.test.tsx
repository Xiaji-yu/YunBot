import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { OverviewPayload } from "../../lib/api/types";
import { settingsFixture } from "../../test/fixtures";
import {
  createOverviewFixture,
  emptyOverviewFixture,
} from "./fixtures";
import { OverviewPage } from "./OverviewPage";
import styles from "./OverviewPage.module.css";
import { useOverviewQuery } from "./queries";
import { useSettingsQuery } from "../settings/queries";

vi.mock("./queries", () => ({ useOverviewQuery: vi.fn() }));
vi.mock("../settings/queries", () => ({ useSettingsQuery: vi.fn() }));

const refetch = vi.fn();

function LocationProbe() {
  const location = useLocation();
  return <output data-testid="location">{location.pathname}{location.search}</output>;
}

function renderOverview() {
  return render(
    <MemoryRouter initialEntries={["/overview"]}>
      <OverviewPage />
      <LocationProbe />
    </MemoryRouter>,
  );
}

function mockOverview(
  data: OverviewPayload | undefined,
  overrides: Record<string, unknown> = {},
) {
  vi.mocked(useOverviewQuery).mockReturnValue({
    data,
    isPending: !data,
    isError: false,
    error: null,
    isFetching: false,
    refetch,
    ...overrides,
  } as unknown as ReturnType<typeof useOverviewQuery>);
}

describe("OverviewPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(useSettingsQuery).mockReturnValue({
      data: settingsFixture,
      isPending: false,
      isError: false,
      isFetching: false,
      error: null,
      refetch: vi.fn(),
    } as unknown as ReturnType<typeof useSettingsQuery>);
  });

  it("renders the runtime, usage, pending and event sections from one snapshot", () => {
    mockOverview(createOverviewFixture());
    renderOverview();

    expect(screen.getByRole("heading", { name: "运行总览" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "运行链路" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "用量与成本" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "待处理事项" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "运行组件" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "最近事件" })).toBeInTheDocument();

    const llm = screen.getByRole("article", { name: "LLM 主备与线路" });
    expect(within(llm).getByText("备用线路")).toBeInTheDocument();
    expect(within(llm).getAllByText("fallback-engine").length).toBeGreaterThan(0);
    expect(within(llm).getByText("调用链")).toBeInTheDocument();

    const bots = screen.getByRole("article", { name: "Bot 连接" });
    expect(within(bots).getByText("123456789")).toBeInTheDocument();
    expect(within(bots).getByText("已连接")).toBeInTheDocument();

    expect(screen.getByRole("heading", { name: "今日 Token" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "今日请求" })).toBeInTheDocument();
    expect(screen.getByText("0.1234")).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "今日 Token 限额使用" }))
      .toHaveAttribute("aria-valuenow", "18");

    const history = screen.getByRole("heading", { name: "历史累计" }).closest("div")?.parentElement;
    expect(history).not.toBeNull();
    const historyList = screen.getByLabelText("历史累计用量");
    expect(within(historyList).getByText("180,000")).toBeInTheDocument();
    expect(within(historyList).getByText("120,000")).toBeInTheDocument();
    expect(within(historyList).getByText("60,000")).toBeInTheDocument();
    expect(within(historyList).getByText("20,000")).toBeInTheDocument();
    expect(within(historyList).getByText("420")).toBeInTheDocument();

    const modelTable = screen.getByRole("table", { name: "今日按模型用量" });
    expect(within(modelTable).getByText("primary-engine")).toBeInTheDocument();
    expect(within(modelTable).getByText("12,000")).toBeInTheDocument();
    expect(within(modelTable).getByText("42")).toBeInTheDocument();
    const routeTable = screen.getByRole("table", { name: "今日按路由用量" });
    expect(within(routeTable).getByText("chat")).toBeInTheDocument();
    expect(within(routeTable).getByText("18,000")).toBeInTheDocument();

    expect(screen.getByText("结果不确定，绝不自动重发。请先确认是否送达，再决定是否手动补发。"))
      .toBeInTheDocument();
    expect(screen.getByText("主动投递被预算拦截")).toBeInTheDocument();
    expect(screen.getByText("晨间摘要")).toBeInTheDocument();
    expect(screen.getByText("已过期")).toBeInTheDocument();

    expect(screen.getByRole("heading", { name: "技能" })).toBeInTheDocument();
    expect(screen.getByText("web_search")).toBeInTheDocument();
    expect(screen.getByText("工程助理")).toBeInTheDocument();
    expect(screen.getByText("Top K")).toBeInTheDocument();
    expect(screen.getByText("0 4 * * *")).toBeInTheDocument();
    expect(screen.getByText("群上下文")).toBeInTheDocument();
    expect(screen.getByText("Vision")).toBeInTheDocument();
    expect(screen.getByText("llm_fallback")).toBeInTheDocument();
  });

  it("switches between 7 and 15 days using the existing series only", async () => {
    const user = userEvent.setup();
    mockOverview(createOverviewFixture());
    renderOverview();

    const usage = screen.getByRole("region", { name: "用量与成本" });
    const table = within(usage).getByRole("table", { name: "近 7 天每日 Token 与请求数" });
    expect(within(table).getAllByRole("row")).toHaveLength(8);
    expect(within(table).getByText("2026-12-20")).toBeInTheDocument();
    expect(within(table).queryByText("2026-12-19")).not.toBeInTheDocument();

    const sevenDays = within(usage).getByRole("button", { name: "7 天" });
    const fifteenDays = within(usage).getByRole("button", { name: "15 天" });
    expect(sevenDays).toHaveAttribute("aria-pressed", "true");
    expect(fifteenDays).toHaveAttribute("aria-pressed", "false");

    await user.click(fifteenDays);

    expect(within(table).getAllByRole("row")).toHaveLength(16);
    expect(within(table).getByText("2026-12-12")).toBeInTheDocument();
    expect(sevenDays).toHaveAttribute("aria-pressed", "false");
    expect(fifteenDays).toHaveAttribute("aria-pressed", "true");
  });

  it("shows an Alert and retry action when the query fails without data", async () => {
    const user = userEvent.setup();
    mockOverview(undefined, {
      isPending: false,
      isError: true,
      error: new Error("network unavailable"),
    });
    renderOverview();

    expect(screen.getByRole("alert")).toHaveTextContent("总览读取失败");
    expect(screen.getByRole("alert")).toHaveTextContent("network unavailable");
    await user.click(screen.getByRole("button", { name: "重新读取" }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it("keeps stable placeholders for partial errors and empty or null data", () => {
    mockOverview({
      ...emptyOverviewFixture,
      errors: ["budget: RuntimeError"],
    });
    renderOverview();

    expect(screen.getByRole("alert")).toHaveTextContent("部分运行数据不可用");
    expect(screen.getByRole("alert")).toHaveTextContent("budget: RuntimeError");
    expect(screen.getByText("暂无模型状态")).toBeInTheDocument();
    expect(screen.getByText("尚未检测到 Bot 连接")).toBeInTheDocument();
    expect(screen.getByText(/预算数据不可用/)).toBeInTheDocument();
    expect(screen.getByText("暂无已注册技能")).toBeInTheDocument();
    expect(screen.getByText("未设置默认人格")).toBeInTheDocument();
    expect(screen.getByText("知识库不可用")).toBeInTheDocument();
    expect(screen.getByText("运行时开关不可用")).toBeInTheDocument();
    expect(screen.getByText("待处理事项暂不可用")).toBeInTheDocument();
    expect(screen.getByText("暂无最近事件")).toBeInTheDocument();
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
  });

  it("surfaces pending-section failures without hiding healthy sections", () => {
    mockOverview(createOverviewFixture({
      pending: {
        errors: ["pending.budget_blocked: RuntimeError"],
        outbox_uncertain: [],
        budget_blocked: null,
        one_shot_jobs: [],
        one_shot_jobs_total: 0,
        one_shot_jobs_errors: 0,
      },
    }));
    renderOverview();

    expect(screen.getByText("部分待处理状态读取失败 · 1 项")).toBeInTheDocument();
    expect(screen.getByText("pending.budget_blocked: RuntimeError")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "LLM 主备与线路" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "今日 Token" })).toBeInTheDocument();
  });

  it("handles missing history and empty today breakdown buckets explicitly", () => {
    mockOverview(createOverviewFixture({
      budget: {
        ...createOverviewFixture().budget!,
        history: null,
        today: {
          ...createOverviewFixture().budget!.today,
          by_model: {},
          by_route: {},
        },
      },
    }));
    renderOverview();

    expect(screen.getByText("历史累计预算暂不可用")).toBeInTheDocument();
    expect(screen.getAllByText("今日暂无调用")).toHaveLength(2);
    expect(screen.queryByRole("table", { name: "今日按模型用量" })).not.toBeInTheDocument();
  });

  it("searches settings and pages from the corner quick search and navigates on click", async () => {
    const user = userEvent.setup();
    mockOverview(createOverviewFixture());
    renderOverview();

    const search = screen.getByRole("searchbox", { name: "快捷搜索" });
    fireEvent.compositionStart(search);
    fireEvent.change(search, { target: { value: "lishi" } });
    expect(screen.queryByRole("region", { name: "快捷搜索结果" })).not.toBeInTheDocument();
    fireEvent.change(search, { target: { value: "历史" } });
    fireEvent.compositionEnd(search);
    expect(search).toHaveValue("历史");

    const settingResult = await screen.findByRole("button", { name: /历史 Token 预算/ });
    await user.click(settingResult);
    expect(search).toHaveValue("");
    expect(screen.getByTestId("location")).toHaveTextContent(
      "/settings?cluster=memory&q=yaml%3Aagent.history_token_budget&key=yaml%3Aagent.history_token_budget",
    );

    await user.type(search, "日志");
    await user.click(await screen.findByRole("button", { name: /^日志/ }));
    expect(screen.getByTestId("location")).toHaveTextContent("/system/logs");
  });

  it("uses fuzzy matching and shows full paths in quick search results", async () => {
    const user = userEvent.setup();
    mockOverview(createOverviewFixture());
    renderOverview();

    const search = screen.getByRole("searchbox", { name: "快捷搜索" });
    await user.type(search, "历史预算");
    const settingResult = await screen.findByRole("button", { name: /历史 Token 预算/ });
    expect(within(settingResult).getByText(/配置 \/ 记忆与知识 \/ 记忆/)).toBeInTheDocument();

    await user.clear(search);
    await user.type(search, "高级");
    const advanced = await screen.findByRole("button", { name: /^高级/ });
    expect(within(advanced).getByText("配置 / 高级")).toBeInTheDocument();
    await user.click(advanced);
    expect(screen.getByTestId("location")).toHaveTextContent("/settings/advanced");
  });

  it("keeps the mobile layout in one semantic flow with named controls", () => {
    mockOverview(createOverviewFixture());
    const { container } = renderOverview();

    expect(container.firstElementChild).toHaveClass(styles.page);
    expect(container.querySelector(`.${styles.statusGrid}`)).toBeInTheDocument();
    expect(container.querySelector(`.${styles.metricGrid}`)).toBeInTheDocument();
    expect(container.querySelector(`.${styles.componentGrid}`)).toBeInTheDocument();

    const range = screen.getByRole("group", { name: "趋势范围" });
    expect(range).toHaveClass(styles.segmented);
    expect(within(range).getAllByRole("button")).toHaveLength(2);
    expect(within(range).getByRole("button", { name: "7 天" }))
      .toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("region", { name: "运行链路" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "刷新总览" })).toBeEnabled();
  });
});
