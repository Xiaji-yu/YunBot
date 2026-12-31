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
import overviewCss from "./OverviewPage.module.css?raw";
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
    const { container } = renderOverview();

    const usage = screen.getByRole("region", { name: "用量与成本" });
    const table = within(usage).getByRole("table", { name: "近 7 天每日 Token 与请求数" });
    expect(within(table).getAllByRole("row")).toHaveLength(8);
    expect(within(table).getByText("2026-12-20")).toBeInTheDocument();
    expect(within(table).queryByText("2026-12-19")).not.toBeInTheDocument();

    // 折线点数与表格行数同步变化。
    const seriesPointCounts = () => Array.from(container.querySelectorAll("polyline[data-series]"))
      .map((line) => (line.getAttribute("points") ?? "").trim().split(/\s+/).length);
    expect(seriesPointCounts()).toEqual([7, 7]);

    const sevenDays = within(usage).getByRole("button", { name: "7 天" });
    const fifteenDays = within(usage).getByRole("button", { name: "15 天" });
    expect(sevenDays).toHaveAttribute("aria-pressed", "true");
    expect(fifteenDays).toHaveAttribute("aria-pressed", "false");

    await user.click(fifteenDays);

    expect(within(table).getAllByRole("row")).toHaveLength(16);
    expect(within(table).getByText("2026-12-12")).toBeInTheDocument();
    expect(sevenDays).toHaveAttribute("aria-pressed", "false");
    expect(fifteenDays).toHaveAttribute("aria-pressed", "true");
    expect(seriesPointCounts()).toEqual([15, 15]);
  });

  it("renders a legend beside the range control and keeps the daily table", () => {
    mockOverview(createOverviewFixture());
    const { container } = renderOverview();

    const chartHead = container.querySelector(`.${styles.chartHead}`);
    expect(chartHead).not.toBeNull();

    const legend = chartHead?.querySelector(`.${styles.chartLegend}`);
    expect(legend).not.toBeNull();
    expect(legend?.querySelectorAll("li")).toHaveLength(2);
    expect(within(legend as HTMLElement).getByText("Prompt")).toBeInTheDocument();
    expect(within(legend as HTMLElement).getByText("Completion")).toBeInTheDocument();

    const range = screen.getByRole("group", { name: "趋势范围" });
    expect(range).toHaveClass(styles.segmented);
    expect(within(range).getAllByRole("button")).toHaveLength(2);
    expect(chartHead?.contains(range)).toBe(true);

    const table = screen.getByRole("table", { name: "近 7 天每日 Token 与请求数" });
    expect(within(table).getAllByRole("row")).toHaveLength(8);

    // 柱状图已换成双序列折线：整块图形 aria-hidden，明细仍由表格承担。
    const chart = container.querySelector(`.${styles.chartWrap}`);
    expect(chart).not.toBeNull();
    expect(chart).toHaveAttribute("aria-hidden", "true");
    expect(chart?.querySelectorAll('polyline[data-series]')).toHaveLength(2);
  });

  it("counts up the three trend summary values", () => {
    mockOverview(createOverviewFixture());
    const { container } = renderOverview();

    const summary = container.querySelector(`.${styles.trendSummary}`);
    expect(summary).not.toBeNull();
    expect(summary?.querySelectorAll('[data-count-up="true"]')).toHaveLength(3);
    expect(within(summary as HTMLElement).getByText("84,000")).toBeInTheDocument();
    expect(within(summary as HTMLElement).getByText("168")).toBeInTheDocument();
    expect(within(summary as HTMLElement).getByText("15,000")).toBeInTheDocument();
  });

  it("drops the bar chart styles and sizes the line chart on the shared scale", () => {
    expect(overviewCss).not.toMatch(/\.barFill/);
    expect(overviewCss).not.toMatch(/\.chartBar/);
    expect(overviewCss).not.toContain("0.28s");
    expect(overviewCss).toMatch(/\.chartWrap\s*\{[^}]*position:\s*relative/);
    expect(overviewCss).toMatch(/\.chartWrap\s*\{[^}]*height:\s*180px/);
    expect(overviewCss).toMatch(
      /@media \(max-width: 420px\)[\s\S]*?\.chartWrap\s*\{[^}]*height:\s*132px/,
    );
    expect(overviewCss).toMatch(/\.chartHead\s*\{[^}]*align-items:\s*center/);
    expect(overviewCss).toMatch(/\.chartLegend\s*\{[^}]*list-style:\s*none/);
    expect(overviewCss).toMatch(/\.chartTooltip\s*\{[^}]*position:\s*absolute/);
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
    const { container } = renderOverview();

    expect(screen.getByText("历史累计预算暂不可用")).toBeInTheDocument();
    expect(screen.getAllByText("今日暂无调用")).toHaveLength(2);
    expect(screen.queryByRole("table", { name: "今日按模型用量" })).not.toBeInTheDocument();
    // 无数据时堆叠条与洞察都不渲染。
    expect(container.querySelectorAll(`.${styles.shareBar}`)).toHaveLength(0);
    expect(container.querySelectorAll(`.${styles.insight}`)).toHaveLength(0);
  });

  it("shows a share bar and one insight per breakdown panel", () => {
    mockOverview(createOverviewFixture());
    const { container } = renderOverview();

    const panels = Array.from(
      container.querySelectorAll(`.${styles.breakdownGrid} > .${styles.panel}`),
    );
    expect(panels).toHaveLength(2);

    for (const panel of panels) {
      const bar = panel.querySelector(`.${styles.shareBar}`);
      const insight = panel.querySelector(`.${styles.insight}`);
      const table = panel.querySelector(`.${styles.tableWrap}`);
      expect(bar).not.toBeNull();
      expect(insight).not.toBeNull();
      expect(table).not.toBeNull();

      // 堆叠条在表格之前，洞察在面板末尾。
      const children = Array.from(panel.children);
      expect(children.indexOf(bar as Element)).toBeLessThan(children.indexOf(table as Element));
      expect(children.indexOf(table as Element)).toBeLessThan(children.indexOf(insight as Element));

      // 单项面板：整条都是强调色，宽度占满。
      const segments = Array.from(bar?.querySelectorAll("span") ?? []) as HTMLElement[];
      expect(segments).toHaveLength(1);
      expect(Number.parseFloat(segments[0].style.width)).toBeCloseTo(100, 3);
      expect(segments[0].getAttribute("style")).toContain("var(--accent)");
    }

    expect(screen.getByRole("img", { name: "今日按模型 Token 占比" })).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "今日按路由 Token 占比" })).toBeInTheDocument();

    const modelPanel = panels[0];
    const routePanel = panels[1];
    expect(modelPanel.querySelector(`.${styles.shareBar} span`))
      .toHaveAttribute("title", "primary-engine 100.0%");
    expect(routePanel.querySelector(`.${styles.shareBar} span`))
      .toHaveAttribute("title", "chat 100.0%");

    // 洞察文案：分母是本面板各项之和，与最宽段 title 的百分比一致。
    expect(within(modelPanel as HTMLElement).getByText("primary-engine 占今日 Token 的 100.0%"))
      .toBeInTheDocument();
    expect(within(routePanel as HTMLElement).getByText("chat 占今日 Token 的 100.0%"))
      .toBeInTheDocument();
    expect(container.querySelectorAll(`.${styles.insight}`)).toHaveLength(2);
    expect(container.querySelectorAll(`.${styles.shareBar}`)).toHaveLength(2);

    // 洞察文案不与现有断言文本重复，现有断言仍然唯一。
    expect(screen.getByText("0.1234")).toBeInTheDocument();
    expect(screen.getByRole("table", { name: "今日按模型用量" })).toBeInTheDocument();
    expect(screen.queryByText("今日暂无调用")).toBeNull();
  });

  it("keeps the breakdown tables but drops the bar and the insight when every bucket is zero", () => {
    mockOverview(createOverviewFixture({
      budget: {
        ...createOverviewFixture().budget!,
        today: {
          ...createOverviewFixture().budget!.today,
          by_model: { "primary-engine": { prompt: 0, completion: 0, requests: 0 } },
          by_route: { chat: { prompt: 0, completion: 0, requests: 0 } },
        },
      },
    }));
    const { container } = renderOverview();

    // 表格与空态文案都不受影响：只有堆叠条与洞察消失（占比分母为 0，没有可说的份额）。
    expect(screen.getByRole("table", { name: "今日按模型用量" })).toBeInTheDocument();
    expect(screen.getByRole("table", { name: "今日按路由用量" })).toBeInTheDocument();
    expect(container.querySelectorAll(`.${styles.shareBar}`)).toHaveLength(0);
    expect(container.querySelectorAll(`.${styles.insight}`)).toHaveLength(0);
    expect(screen.queryByText(/占今日 Token 的/)).toBeNull();
  });

  it("sizes the share bar and the insight on the shared tokens", () => {
    expect(overviewCss).toMatch(/\.shareBar\s*\{[^}]*display:\s*flex/);
    expect(overviewCss).toMatch(/\.shareBar\s*\{[^}]*height:\s*8px/);
    expect(overviewCss).toMatch(/\.shareBar\s*\{[^}]*margin-top:\s*var\(--space-3\)/);
    expect(overviewCss).toMatch(/\.shareBar\s*\{[^}]*overflow:\s*hidden/);
    expect(overviewCss).toMatch(/\.shareBar\s*\{[^}]*border-radius:\s*var\(--radius-sm\)/);
    expect(overviewCss).toMatch(/\.shareBar\s*>\s*span\s*\{[^}]*min-width:\s*0/);
    expect(overviewCss).toMatch(/\.shareBar\s*>\s*span\s*\{[^}]*height:\s*100%/);
    expect(overviewCss).toMatch(/\.insight\s*\{[^}]*margin-top:\s*var\(--space-3\)/);
    expect(overviewCss).toMatch(/\.insight\s*\{[^}]*color:\s*var\(--muted\)/);
    expect(overviewCss).toMatch(/\.insight\s*\{[^}]*font-size:\s*12px/);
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

  it("keeps page spacing on the shared scale and stacks metric cards below 560px", () => {
    expect(overviewCss).toMatch(/\.page\s*\{[^}]*gap:\s*var\(--space-6\)/);
    expect(overviewCss).toMatch(/\.section\s*\{[^}]*gap:\s*var\(--space-4\)/);
    expect(overviewCss).toMatch(/\.metricGrid\s*\{[^}]*gap:\s*var\(--space-5\)/);
    expect(overviewCss).toMatch(/@media \(max-width: 560px\)[\s\S]*?\.metricGrid\s*\{[^}]*grid-template-columns:\s*minmax\(0, 1fr\)/);
    expect(overviewCss).not.toContain("max-width: 359px");
  });

  it("aligns every section heading on one 32px index column", () => {
    expect(overviewCss).toMatch(/\.sectionHeading\s*\{[^}]*grid-template-columns:\s*32px minmax\(0, 1fr\) auto/);
    expect(overviewCss).toMatch(/\.sectionIndex\s*\{[^}]*width:\s*32px/);
    expect(overviewCss).toMatch(/\.sectionIndex\s*\{[^}]*height:\s*32px/);
    expect(overviewCss).not.toMatch(/\.sectionIndex\s*\{[^}]*width:\s*34px/);
  });

  it("keeps every gap and grid-item padding on the shared scale", () => {
    expect(overviewCss).not.toMatch(/(?:^|[\s{])(?:row-|column-)?gap:\s*\d+px/);
    expect(overviewCss).toMatch(/\.pendingSummary\s*>\s*div\s*\{[^}]*padding:\s*var\(--space-\d\)/);
    expect(overviewCss).toMatch(/\.historySummary\s*>\s*div\s*\{[^}]*padding:\s*var\(--space-\d\)/);
    expect(overviewCss).toMatch(/\.eventList\s*>\s*li\s*\{[^}]*padding:\s*var\(--space-\d\)/);
    expect(overviewCss).toMatch(/\.facts\s*>\s*div\s*\{[^}]*padding:\s*var\(--space-\d\)/);
  });

  it("wraps each metric card in a tray with a fixed slot", () => {
    mockOverview(createOverviewFixture());
    const { container } = renderOverview();

    const trays = Array.from(container.querySelectorAll(`.${styles.metricTray}`));
    expect(trays).toHaveLength(4);
    for (const tray of trays) {
      expect(tray.querySelectorAll(`.${styles.metricSlot}`)).toHaveLength(1);
      expect(tray.querySelector(`.${styles.metric}`)).not.toBeNull();
    }

    // 成本卡没有序列数据：插槽是空占位但必须存在，保证四卡等高。
    const costCard = screen.getByRole("heading", { name: "今日成本（估算）" })
      .closest(`.${styles.metricTray}`);
    expect(costCard).not.toBeNull();
    const costSlot = costCard?.querySelector(`.${styles.metricSlot}`);
    expect(costSlot).not.toBeNull();
    expect(costSlot?.children).toHaveLength(0);
  });

  it("keeps the limit progress bar semantics inside the slot", () => {
    mockOverview(createOverviewFixture());
    renderOverview();

    const bar = screen.getByRole("progressbar", { name: "今日 Token 限额使用" });
    expect(bar).toHaveAttribute("aria-valuenow", "18");
    expect(bar.closest(`.${styles.metricSlot}`)).not.toBeNull();
  });

  it("wraps integer metrics in CountUp and keeps final text in tests", () => {
    mockOverview(createOverviewFixture());
    renderOverview();

    const historyList = screen.getByLabelText("历史累计用量");
    expect(historyList.querySelectorAll('[data-count-up="true"]')).toHaveLength(5);
    expect(within(historyList).getByText("180,000")).toBeInTheDocument();
    expect(within(historyList).getByText("120,000")).toBeInTheDocument();
    expect(within(historyList).getByText("60,000")).toBeInTheDocument();
    expect(within(historyList).getByText("20,000")).toBeInTheDocument();
    expect(within(historyList).getByText("420")).toBeInTheDocument();

    // 成本是 4 位小数，不做递增。
    expect(screen.getByText("0.1234").closest('[data-count-up="true"]')).toBeNull();
  });

  it("keeps the slot but drops the progress bar when no daily limit is set", () => {
    mockOverview(createOverviewFixture({
      budget: { ...createOverviewFixture().budget!, daily_tokens: 0 },
    }));
    const { container } = renderOverview();

    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
    expect(screen.getByText("不限")).toBeInTheDocument();
    expect(container.querySelectorAll(`.${styles.metricSlot}`)).toHaveLength(4);
  });

  it("keeps the tray padding, the concentric radius and the fixed slot height on tokens", () => {
    expect(overviewCss).toMatch(/\.metricTray\s*\{[^}]*background:\s*var\(--paper-sunken\)/);
    expect(overviewCss).toMatch(/\.metricTray\s*\{[^}]*padding:\s*var\(--space-2\)/);
    expect(overviewCss).toMatch(
      /\.metricTray\s*\{[^}]*border-radius:\s*calc\(var\(--metric-inner-radius\)\s*\+\s*var\(--tray-pad\)\)/,
    );
    expect(overviewCss).toMatch(/\.metricSlot\s*\{[^}]*height:\s*32px/);
    expect(overviewCss).toMatch(/\.metricSlot\s*\{[^}]*margin-top:\s*var\(--space-2\)/);
  });

  it("keeps hover lift behind a fine pointer query and unifies motion tokens", () => {
    expect(overviewCss).toMatch(/@media \(hover: hover\) and \(pointer: fine\)/);
    expect(overviewCss).not.toMatch(/(?:transition|animation)[^;]*\b0\.(?:18|22|28|32)s/);
    expect(overviewCss).toMatch(/\.activeModel\s*\{[^}]*color:\s*var\(--ink\)/);
  });

  it("keeps the classic panel transition from overriding the site reveal fade", () => {
    // 经典墨绿的过渡必须让位给 .site-reveal-block（构建线结束时的文本淡入），
    // 但外观属性（圆角/阴影）必须全程留在未限定的经典规则上，否则构建线期间会回落到
    // 不分主题的 .panel/.metric 规则、结束后再跳变。:not() 里的类名必须包 :global()，
    // 否则 CSS Modules 会哈希掉它、限定静默失效。
    expect(overviewCss.match(/:not\(:global\(\.site-reveal-block\)\)/g) ?? []).toHaveLength(2);

    // 限定规则：只负责 transition，不带外观属性，也不给经典过渡补 opacity。
    const guarded =
      overviewCss.match(
        /:global\(html\[data-theme="classic"\]\) \.panel:not\(:global\(\.site-reveal-block\)\),[\s\S]*?\{[^}]*\}/,
      )?.[0] ?? "";
    expect(guarded).toMatch(/transition:/);
    expect(guarded).toMatch(/box-shadow var\(--motion-fast\) var\(--ease\)/);
    expect(guarded).toMatch(/transform var\(--motion-fast\) var\(--ease\)/);
    expect(guarded).not.toMatch(/border-radius/);
    expect(guarded).not.toMatch(/opacity/);

    // 未限定规则：外观属性保持原样，且不再写 transition。
    const plain =
      overviewCss.match(
        /:global\(html\[data-theme="classic"\]\) \.panel,\s*:global\(html\[data-theme="classic"\]\) \.metric\s*\{[^}]*\}/,
      )?.[0] ?? "";
    expect(plain).toMatch(/border-color:\s*var\(--line-soft\)/);
    expect(plain).toMatch(/border-radius:\s*var\(--radius-md\)/);
    expect(plain).toMatch(/box-shadow:\s*0 12px 30px -26px/);
    expect(plain).not.toMatch(/transition/);
  });
});
