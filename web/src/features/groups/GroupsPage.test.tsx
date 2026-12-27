import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  createGroupStatsFixture,
  createManyGroupsFixture,
  disabledGroupStatsFixture,
  emptyGroupStatsFixture,
  groupStatsFixture,
} from "./fixtures";
import { GroupsPage } from "./GroupsPage";
import styles from "./GroupsPage.module.css";
import type { GroupStatsPayload } from "./types";
import { useGroupStatsQuery } from "./queries";

vi.mock("./queries", () => ({ useGroupStatsQuery: vi.fn() }));

const refetch = vi.fn();

function mockStats(
  data: GroupStatsPayload | undefined,
  overrides: Record<string, unknown> = {},
) {
  vi.mocked(useGroupStatsQuery).mockReturnValue({
    data,
    isPending: !data,
    isError: false,
    error: null,
    isFetching: false,
    refetch,
    ...overrides,
  } as unknown as ReturnType<typeof useGroupStatsQuery>);
}

function LocationProbe() {
  const location = useLocation();
  return <output data-testid="location">{location.pathname}{location.search}</output>;
}

function renderPage(initial = "/data/groups") {
  return render(
    <MemoryRouter basename="/" initialEntries={[initial]}>
      <GroupsPage />
      <LocationProbe />
    </MemoryRouter>,
  );
}

describe("GroupsPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockStats(groupStatsFixture);
  });

  it("renders both windows, rankings, words, hours and privacy notice", () => {
    renderPage();

    expect(screen.getByRole("heading", { name: "群统计" })).toBeInTheDocument();
    expect(screen.getByText(/仍包含 QQ 号和昵称等可识别信息/)).toBeInTheDocument();
    expect(screen.getByText("群聊数量")).toBeInTheDocument();
    expect(screen.getByText("上周发言")).toBeInTheDocument();
    expect(screen.getByText("本周发言")).toBeInTheDocument();

    const card = screen.getByRole("article", { name: "群聊 100001" });
    const last = within(card).getByRole("region", { name: "上周 · 群 100001" });
    expect(within(last).getByText("2026-12-14 ~ 2026-12-20")).toBeInTheDocument();
    expect(within(last).getByText("阿青")).toBeInTheDocument();
    expect(within(last).getByText("10001")).toBeInTheDocument();
    expect(within(last).getByText("42 条 · 35%")).toBeInTheDocument();
    expect(within(last).getByText("部署")).toBeInTheDocument();
    expect(within(last).getByText("×9")).toBeInTheDocument();
    expect(within(last).getByRole("img", { name: /24 小时发言分布/ })).toBeInTheDocument();

    const current = within(card).getByRole("region", { name: "本周（进行中） · 群 100001" });
    expect(within(current).getByText("发布")).toBeInTheDocument();
    expect(within(card).getByText("2/2 个窗口有记录")).toBeInTheDocument();

    expect(screen.getByRole("article", { name: "群聊 100003" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "刷新群统计" })).toBeEnabled();
  });

  it("keeps only the time window in the URL and the group filter in component state", async () => {
    const user = userEvent.setup();
    renderPage("/data/groups?window=current&group=100001");

    expect(screen.getByRole("button", { name: "本周" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByLabelText("群聊筛选")).toHaveValue("");
    expect(screen.getAllByRole("article", { name: /^群聊 / }).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByTestId("location")).not.toHaveTextContent("group=");

    await user.click(screen.getByRole("button", { name: "上周" }));
    expect(screen.getByTestId("location")).toHaveTextContent("window=last");
    expect(screen.getByRole("button", { name: "上周" })).toHaveAttribute("aria-pressed", "true");

    await user.selectOptions(screen.getByLabelText("群聊筛选"), "100002");
    expect(screen.getByTestId("location")).not.toHaveTextContent("group=");
    expect(screen.getByRole("article", { name: "群聊 100002" })).toBeInTheDocument();

    await user.selectOptions(screen.getByLabelText("群聊筛选"), "");
    expect(screen.getByTestId("location")).not.toHaveTextContent("group=");
    expect(screen.getAllByRole("article", { name: /^群聊 / }).length).toBeGreaterThanOrEqual(1);

    await user.click(screen.getByRole("button", { name: "两周对比" }));
    expect(screen.getByTestId("location")).not.toHaveTextContent("window=");
  });

  it("limits rendered groups and resets the limit after filter changes", async () => {
    const user = userEvent.setup();
    mockStats(createManyGroupsFixture(6));
    renderPage();

    expect(screen.getAllByRole("article", { name: /^群聊 / })).toHaveLength(4);
    expect(screen.getByText("已显示 4 / 6 个群聊")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /加载更多群聊（剩余 2）/ }));
    expect(screen.getAllByRole("article", { name: /^群聊 / })).toHaveLength(6);
    expect(screen.getByText("已显示 6 / 6 个群聊")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "收起群聊" }));
    expect(screen.getAllByRole("article", { name: /^群聊 / })).toHaveLength(4);

    await user.click(screen.getByRole("button", { name: /加载更多群聊/ }));
    await user.selectOptions(screen.getByLabelText("群聊筛选"), "700002");
    expect(screen.getAllByRole("article", { name: /^群聊 / })).toHaveLength(1);

    await user.selectOptions(screen.getByLabelText("群聊筛选"), "");
    expect(screen.getAllByRole("article", { name: /^群聊 / })).toHaveLength(4);
  });

  it("shows disabled, empty, legacy-group and missing-window states", async () => {
    const user = userEvent.setup();

    mockStats(disabledGroupStatsFixture);
    const { unmount } = renderPage();
    expect(screen.getByText("群统计未开启")).toBeInTheDocument();
    expect(screen.getByText(/AGENT_GROUP_STATS/)).toBeInTheDocument();
    expect(screen.queryByLabelText("群聊筛选")).not.toBeInTheDocument();
    unmount();

    mockStats(emptyGroupStatsFixture);
    const emptyView = renderPage();
    expect(screen.getByText("暂无群聊发言记录")).toBeInTheDocument();
    expect(screen.getByText("上周与本周都没有任何群的发言记录。")).toBeInTheDocument();
    emptyView.unmount();

    mockStats(emptyGroupStatsFixture);
    const emptyWindowView = renderPage("/data/groups?window=last");
    expect(screen.getByText("上周没有任何群的发言记录。")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "查看两周对比" })).toBeInTheDocument();
    emptyWindowView.unmount();

    mockStats(groupStatsFixture);
    const legacyView = renderPage("/data/groups?group=999999");
    expect(screen.getByLabelText("群聊筛选")).toHaveValue("");
    expect(screen.getByTestId("location")).not.toHaveTextContent("group=");
    expect(screen.getByRole("article", { name: "群聊 100001" })).toBeInTheDocument();
    legacyView.unmount();

    mockStats(groupStatsFixture);
    renderPage("/data/groups?window=current");
    await user.selectOptions(screen.getByLabelText("群聊筛选"), "100002");
    expect(screen.getByText("所选时间范围内没有该群聊的记录")).toBeInTheDocument();
    expect(screen.getByTestId("location")).not.toHaveTextContent("group=");
  });

  it("renders a missing side as no record in a two-week comparison", () => {
    mockStats(groupStatsFixture);
    renderPage();

    const card = screen.getByRole("article", { name: "群聊 100002" });
    expect(within(card).getByText("1/2 个窗口有记录")).toBeInTheDocument();
    expect(within(card).getByRole("region", { name: "上周 · 群 100002" })).toBeInTheDocument();
    const current = within(card).getByRole("region", { name: "本周（进行中） · 群 100002" });
    expect(within(current).getByText("无记录")).toBeInTheDocument();
  });

  it("supports legacy payloads without windows and shows loading and error states", async () => {
    const user = userEvent.setup();
    mockStats(createGroupStatsFixture({ windows: undefined }));
    const { unmount } = renderPage();
    expect(screen.getByRole("region", { name: "上周 · 群 100001" })).toBeInTheDocument();
    unmount();

    mockStats(undefined, { isPending: true });
    const loading = renderPage();
    expect(screen.getByText(/正在读取群统计/)).toBeInTheDocument();
    loading.unmount();

    mockStats(undefined, {
      isPending: false,
      isError: true,
      error: new Error("network unavailable"),
    });
    renderPage();
    expect(screen.getByRole("alert")).toHaveTextContent("群统计读取失败");
    expect(screen.getByRole("alert")).toHaveTextContent("network unavailable");
    await user.click(screen.getByRole("button", { name: "重新读取" }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it("surfaces partial payload errors and stale refresh failures without hiding data", () => {
    mockStats(createGroupStatsFixture({ error: "RuntimeError" }), {
      isError: true,
      error: new Error("自动刷新超时"),
    });
    renderPage();

    expect(screen.getByText("部分数据读取失败")).toBeInTheDocument();
    expect(screen.getByText(/RuntimeError/)).toBeInTheDocument();
    expect(screen.getByText("自动刷新失败")).toBeInTheDocument();
    expect(screen.getByText(/自动刷新超时/)).toBeInTheDocument();
    expect(screen.getByRole("article", { name: "群聊 100001" })).toBeInTheDocument();
  });

  it("keeps the mobile layout in one semantic flow with named controls", async () => {
    const user = userEvent.setup();
    const { container } = renderPage();
    expect(container.firstElementChild).toHaveClass(styles.page);
    expect(container.querySelector(`.${styles.toolbar}`)).toBeInTheDocument();
    expect(container.querySelector(`.${styles.groupList}`)).toBeInTheDocument();

    const filters = screen.getByRole("region", { name: "群统计筛选" });
    expect(within(filters).getByRole("group", { name: "时间范围" })).toBeInTheDocument();
    expect(within(filters).getAllByRole("button")).toHaveLength(3);
    expect(screen.getByLabelText("群聊筛选")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "刷新群统计" }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });
});
