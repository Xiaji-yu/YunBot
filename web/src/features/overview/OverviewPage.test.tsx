import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { OverviewPayload } from "../../lib/api/types";
import {
  createOverviewFixture,
  emptyOverviewFixture,
} from "./fixtures";
import { OverviewPage } from "./OverviewPage";
import styles from "./OverviewPage.module.css";
import { useOverviewQuery } from "./queries";

vi.mock("./queries", () => ({ useOverviewQuery: vi.fn() }));

const refetch = vi.fn();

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
  });

  it("renders the runtime, usage, pending and event sections from one snapshot", () => {
    mockOverview(createOverviewFixture());
    render(<OverviewPage />);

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
    render(<OverviewPage />);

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
    render(<OverviewPage />);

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
    render(<OverviewPage />);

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
    render(<OverviewPage />);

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
    render(<OverviewPage />);

    expect(screen.getByText("历史累计预算暂不可用")).toBeInTheDocument();
    expect(screen.getAllByText("今日暂无调用")).toHaveLength(2);
    expect(screen.queryByRole("table", { name: "今日按模型用量" })).not.toBeInTheDocument();
  });

  it("keeps the mobile layout in one semantic flow with named controls", () => {
    mockOverview(createOverviewFixture());
    const { container } = render(<OverviewPage />);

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
