import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { PageHeader } from "../../components/PageHeader";
import { EmptyPanel, ErrorPanel, LoadingPanel } from "../../components/StateViews";
import { useGroupStatsQuery } from "./queries";
import type {
  GroupStatsGroup,
  GroupStatsPayload,
  GroupStatsTopUser,
  GroupStatsWindow,
} from "./types";
import styles from "./GroupsPage.module.css";

const PAGE_SIZE = 4;

type WindowFilter = "all" | "last" | "current";

const WINDOW_OPTIONS: Array<{ value: WindowFilter; label: string }> = [
  { value: "all", label: "两周对比" },
  { value: "last", label: "上周" },
  { value: "current", label: "本周" },
];

const numberFormatter = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 1 });
const dateTimeFormatter = new Intl.DateTimeFormat("zh-CN", {
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
});

interface NormalizedWindow {
  key: string;
  label: string;
  start: string;
  end: string;
  groups: GroupStatsGroup[];
}

function formatNumber(value: number | null | undefined) {
  return typeof value === "number" && Number.isFinite(value)
    ? numberFormatter.format(value)
    : "—";
}

function formatPercent(value: number | null | undefined) {
  return typeof value === "number" && Number.isFinite(value)
    ? numberFormatter.format(value)
    : "0";
}

function formatTimestamp(seconds: number | null | undefined) {
  if (typeof seconds !== "number" || !Number.isFinite(seconds) || seconds <= 0) return "—";
  const date = new Date(seconds * 1_000);
  return Number.isNaN(date.getTime()) ? "—" : dateTimeFormatter.format(date);
}

function normalizeGroup(raw: GroupStatsGroup): GroupStatsGroup {
  const groupId = raw.group_id === undefined || raw.group_id === null
    ? ""
    : String(raw.group_id);
  return {
    group_id: groupId,
    msgs: typeof raw.msgs === "number" && Number.isFinite(raw.msgs) ? raw.msgs : 0,
    users: typeof raw.users === "number" && Number.isFinite(raw.users) ? raw.users : 0,
    window_total:
      typeof raw.window_total === "number" && Number.isFinite(raw.window_total)
        ? raw.window_total
        : 0,
    top: Array.isArray(raw.top) ? raw.top : [],
    words: Array.isArray(raw.words) ? raw.words : [],
    hours: raw.hours && typeof raw.hours === "object" ? raw.hours : {},
  };
}

function normalizeWindows(data: GroupStatsPayload): NormalizedWindow[] {
  const rawWindows: GroupStatsWindow[] = Array.isArray(data.windows) ? data.windows : [];
  if (rawWindows.length) {
    return rawWindows.map((window, index) => {
      const key = window.key || (index === 0 ? "last" : "current");
      return {
        key,
        label:
          window.label ||
          (key === "last" ? "上周" : key === "current" ? "本周（进行中）" : "统计窗口"),
        start: typeof window.start === "string" ? window.start : "",
        end: typeof window.end === "string" ? window.end : "",
        groups: (Array.isArray(window.groups) ? window.groups : [])
          .map(normalizeGroup)
          .filter((group) => String(group.group_id).length > 0),
      };
    });
  }

  const legacyGroups = (Array.isArray(data.groups) ? data.groups : [])
    .map(normalizeGroup)
    .filter((group) => String(group.group_id).length > 0);
  if (legacyGroups.length || data.window) {
    return [
      {
        key: "last",
        label: "上周",
        start: typeof data.window?.start === "string" ? data.window.start : "",
        end: typeof data.window?.end === "string" ? data.window.end : "",
        groups: legacyGroups,
      },
    ];
  }
  return [];
}

function windowGroupIds(windows: NormalizedWindow[]) {
  const ids: string[] = [];
  const seen = new Set<string>();
  for (const window of windows) {
    for (const group of window.groups) {
      const id = String(group.group_id);
      if (!seen.has(id)) {
        seen.add(id);
        ids.push(id);
      }
    }
  }
  return ids;
}

function sumWindowTotal(window: NormalizedWindow | undefined) {
  if (!window) return null;
  return window.groups.reduce((sum, group) => sum + group.window_total, 0);
}

function groupFor(window: NormalizedWindow, groupId: string) {
  return window.groups.find((group) => String(group.group_id) === groupId);
}

export function GroupsPage() {
  const query = useGroupStatsQuery();
  const [searchParams, setSearchParams] = useSearchParams();
  const rawWindow = searchParams.get("window");
  const windowFilter: WindowFilter =
    rawWindow === "last" || rawWindow === "current" ? rawWindow : "all";
  const [groupFilter, setGroupFilter] = useState("");
  const filterKey = `${windowFilter}\u0000${groupFilter}`;
  const [limitState, setLimitState] = useState({ key: filterKey, count: PAGE_SIZE });
  const pageLimit = limitState.key === filterKey ? limitState.count : PAGE_SIZE;
  const hasLegacyGroupParam = searchParams.has("group");

  useEffect(() => {
    if (!hasLegacyGroupParam) return;
    const next = new URLSearchParams(searchParams);
    next.delete("group");
    setSearchParams(next, { replace: true });
  }, [hasLegacyGroupParam, searchParams, setSearchParams]);

  const data = query.data;
  const windows = useMemo(() => (data ? normalizeWindows(data) : []), [data]);
  const allGroupIds = useMemo(() => windowGroupIds(windows), [windows]);

  function updateWindow(value: WindowFilter) {
    const next = new URLSearchParams(searchParams);
    if (value === "all") next.delete("window");
    else next.set("window", value);
    setLimitState({ key: `${value}\u0000${groupFilter}`, count: PAGE_SIZE });
    setSearchParams(next, { replace: true });
  }

  function changeGroup(value: string) {
    setGroupFilter(value);
    setLimitState({ key: `${windowFilter}\u0000${value}`, count: PAGE_SIZE });
  }

  function setPageLimit(count: number) {
    setLimitState({ key: filterKey, count });
  }

  const header = (
    <PageHeader
      code="10"
      title="群统计"
      description="查看上周与本周的群发言聚合；仅统计条数、名片快照、词频与时段，不包含消息正文。"
      actions={
        <div className={styles.headerMeta}>
          <span className={styles.sync}>
            {data ? `更新于 ${formatTimestamp(data.generated_at)}` : "等待首次读取"}
          </span>
          <Button
            type="button"
            variant="secondary"
            onClick={() => void query.refetch()}
            disabled={query.isFetching}
          >
            {query.isFetching ? "读取中…" : "刷新群统计"}
          </Button>
        </div>
      }
    />
  );

  if (!data) {
    return (
      <div className={styles.page} data-testid="groups-page">
        {header}
        {query.isError ? (
          <ErrorPanel
            title="群统计读取失败"
            message={query.error instanceof Error ? query.error.message : "无法读取群统计，请稍后重试。"}
            onRetry={() => void query.refetch()}
          />
        ) : (
          <LoadingPanel label="正在读取群统计" />
        )}
      </div>
    );
  }

  const selectedWindows =
    windowFilter === "all" ? windows : windows.filter((window) => window.key === windowFilter);
  const selectedWindowIds = windowGroupIds(selectedWindows);
  const selectedWindowGroupSet = new Set(selectedWindowIds);
  const groupKnown = groupFilter ? allGroupIds.includes(groupFilter) : false;
  const groupHasRecordInSelectedWindows = groupFilter
    ? selectedWindowGroupSet.has(groupFilter)
    : false;
  const displayedGroupIds = groupFilter
    ? groupKnown
      ? [groupFilter]
      : []
    : selectedWindowIds;
  const visibleGroupIds =
    groupFilter && !groupHasRecordInSelectedWindows && groupKnown
      ? []
      : displayedGroupIds.slice(0, pageLimit);
  const groupOptions =
    groupFilter && !allGroupIds.includes(groupFilter)
      ? [...allGroupIds, groupFilter]
      : allGroupIds;
  const lastWindow = windows.find((window) => window.key === "last");
  const currentWindow = windows.find((window) => window.key === "current");
  const lastTotal = sumWindowTotal(lastWindow);
  const currentTotal = sumWindowTotal(currentWindow);
  const payloadError = data.error ? String(data.error) : "";

  let emptyTitle = "";
  let emptyDescription = "";
  if (groupFilter && !groupKnown) {
    emptyTitle = "未找到该群聊记录";
    emptyDescription = "当前返回的统计中没有这个群聊，请清除群聊筛选或确认群号是否正确。";
  } else if (groupFilter && !groupHasRecordInSelectedWindows) {
    emptyTitle = "所选时间范围内没有该群聊的记录";
    emptyDescription = "可以切换到两周对比，或清除群聊筛选查看其他群聊。";
  } else if (displayedGroupIds.length === 0) {
    emptyTitle = "暂无群聊发言记录";
    emptyDescription =
      data.enabled === false
        ? "群统计尚未开启，没有可展示的群活跃度数据。"
        : windowFilter === "last"
          ? "上周没有任何群的发言记录。"
          : windowFilter === "current"
            ? "本周（进行中）还没有任何群的发言记录。"
            : "上周与本周都没有任何群的发言记录。";
  }

  return (
    <div className={styles.page} data-testid="groups-page">
      {header}

      {query.isError ? (
        <Alert tone="danger" title="自动刷新失败">
          当前显示上次成功读取的数据。
          {query.error instanceof Error ? ` ${query.error.message}` : ""}
        </Alert>
      ) : null}

      {payloadError ? (
        <Alert tone="warning" title="部分数据读取失败">
          统计聚合返回错误：{payloadError}。页面仍显示当前可用的部分数据。
        </Alert>
      ) : null}

      {data.enabled === false ? (
        <EmptyPanel
          title="群统计未开启"
          description="当前未开启 AGENT_GROUP_STATS（群统计），因此没有可展示的群活跃度数据。"
        />
      ) : (
        <>
          <Alert tone="info" title="隐私提示">
            群统计仅返回聚合数据与昵称快照，仍包含 QQ 号和昵称等可识别信息，不包含消息正文；请勿公开分享截图。
          </Alert>

          <section className={styles.toolbar} aria-label="群统计筛选">
            <div className={styles.filterField}>
              <span className={styles.filterLabel} id="window-filter-label">
                时间范围
              </span>
              <div className={styles.segmented} role="group" aria-labelledby="window-filter-label">
                {WINDOW_OPTIONS.map((option) => (
                  <button
                    key={option.value}
                    type="button"
                    aria-pressed={windowFilter === option.value}
                    onClick={() => updateWindow(option.value)}
                  >
                    {option.label}
                  </button>
                ))}
              </div>
            </div>

            <div className={styles.filterField}>
              <label htmlFor="group-filter">群聊筛选</label>
              <select
                id="group-filter"
                value={groupFilter}
                onChange={(event) => changeGroup(event.target.value)}
              >
                <option value="">全部群聊</option>
                {groupOptions.map((groupId) => (
                  <option key={groupId} value={groupId}>
                    群 {groupId}
                    {!allGroupIds.includes(groupId) ? "（无记录）" : ""}
                  </option>
                ))}
              </select>
            </div>
          </section>

          <dl className={styles.summary} aria-label="群统计摘要">
            <div>
              <dt>群聊数量</dt>
              <dd>{allGroupIds.length}</dd>
            </div>
            <div>
              <dt>上周发言</dt>
              <dd>{lastTotal === null ? "—" : formatNumber(lastTotal)}</dd>
            </div>
            <div>
              <dt>本周发言</dt>
              <dd>{currentTotal === null ? "—" : formatNumber(currentTotal)}</dd>
            </div>
            <div>
              <dt>当前显示</dt>
              <dd>{visibleGroupIds.length}</dd>
            </div>
          </dl>

          {emptyTitle ? (
            <div className={styles.emptyWrap}>
              <EmptyPanel title={emptyTitle} description={emptyDescription}>
                {groupFilter ? (
                  <Button variant="secondary" onClick={() => changeGroup("")}>
                    清除群聊筛选
                  </Button>
                ) : windowFilter !== "all" ? (
                  <Button variant="secondary" onClick={() => updateWindow("all")}>
                    查看两周对比
                  </Button>
                ) : null}
              </EmptyPanel>
            </div>
          ) : (
            <>
              <div className={styles.groupList}>
                {visibleGroupIds.map((groupId) => (
                  <GroupCard key={groupId} groupId={groupId} windows={selectedWindows} />
                ))}
              </div>

              {displayedGroupIds.length > PAGE_SIZE || pageLimit > PAGE_SIZE ? (
                <div className={styles.loadMore}>
                  <span aria-live="polite">
                    已显示 {visibleGroupIds.length} / {displayedGroupIds.length} 个群聊
                  </span>
                  {visibleGroupIds.length < displayedGroupIds.length ? (
                    <Button
                      variant="secondary"
                      onClick={() => setPageLimit(pageLimit + PAGE_SIZE)}
                    >
                      加载更多群聊（剩余 {displayedGroupIds.length - visibleGroupIds.length}）
                    </Button>
                  ) : (
                    <Button variant="ghost" onClick={() => setPageLimit(PAGE_SIZE)}>
                      收起群聊
                    </Button>
                  )}
                </div>
              ) : null}
            </>
          )}
        </>
      )}
    </div>
  );
}

function GroupCard({
  groupId,
  windows,
}: {
  groupId: string;
  windows: NormalizedWindow[];
}) {
  const withData = windows.filter((window) => Boolean(groupFor(window, groupId))).length;

  return (
    <article className={styles.groupCard} aria-label={`群聊 ${groupId}`}>
      <header className={styles.groupHeader}>
        <div className={styles.groupTitle}>
          <span className="mono">GROUP / {groupId}</span>
          <h2>群聊 {groupId}</h2>
        </div>
        <span className={styles.groupBadge}>
          {withData}/{windows.length || 1} 个窗口有记录
        </span>
      </header>

      <div
        className={`${styles.windowGrid} ${windows.length === 1 ? styles.windowGridSingle : ""}`}
      >
        {windows.length ? (
          windows.map((window) => (
            <GroupWindow
              key={window.key}
              groupId={groupId}
              window={window}
              group={groupFor(window, groupId)}
            />
          ))
        ) : (
          <div className={styles.noRecord}>无记录</div>
        )}
      </div>
    </article>
  );
}

function GroupWindow({
  groupId,
  window,
  group,
}: {
  groupId: string;
  window: NormalizedWindow;
  group: GroupStatsGroup | undefined;
}) {
  const range = window.start || window.end ? `${window.start || "—"} ~ ${window.end || "—"}` : "区间未提供";

  return (
    <section className={styles.windowPanel} aria-label={`${window.label} · 群 ${groupId}`}>
      <div className={styles.windowHeader}>
        <h3>{window.label}</h3>
        <span className="mono">{range}</span>
      </div>

      {!group ? (
        <div className={styles.noRecord}>无记录</div>
      ) : (
        <>
          <dl className={styles.stats}>
            <div>
              <dt>发言条数</dt>
              <dd>{formatNumber(group.window_total)}</dd>
            </div>
            <div>
              <dt>参与人数</dt>
              <dd>{formatNumber(group.users)}</dd>
            </div>
          </dl>

          <div className={styles.subsection}>
            <h4>活跃群友 TOP {group.top?.length ?? 0}</h4>
            {group.top?.length ? (
              <ol className={styles.topList}>
                {group.top.map((user, index) => (
                  <TopUserRow key={`${String(user.user_id)}-${index}`} user={user} />
                ))}
              </ol>
            ) : (
              <p className={styles.emptyText}>暂无活跃群友数据</p>
            )}
          </div>

          <div className={styles.subsection}>
            <h4>高频词 TOP {group.words?.length ?? 0}</h4>
            {group.words?.length ? (
              <ul className={styles.wordList} aria-label={`群 ${groupId} 高频词`}>
                {group.words.map((item, index) => (
                  <li key={`${item.word}-${index}`}>
                    <span>{item.word}</span>
                    <em>×{formatNumber(item.count)}</em>
                  </li>
                ))}
              </ul>
            ) : (
              <p className={styles.emptyText}>暂无高频词</p>
            )}
          </div>

          <div className={styles.subsection}>
            <h4>小时分布</h4>
            <HourHistogram hours={group.hours} />
          </div>
        </>
      )}
    </section>
  );
}

function TopUserRow({ user }: { user: GroupStatsTopUser }) {
  const userId = String(user.user_id);
  const nickname = user.nickname?.trim() ?? "";
  return (
    <li className={styles.topItem}>
      <div className={styles.topPerson}>
        <strong>{nickname || userId}</strong>
        {nickname ? <code>{userId}</code> : null}
      </div>
      <span className={styles.topMeta}>
        {formatNumber(user.msgs)} 条 · {formatPercent(user.pct)}%
      </span>
    </li>
  );
}

function HourHistogram({ hours }: { hours?: Record<string, number> }) {
  const counts = Array.from({ length: 24 }, (_, hour) => {
    const value = hours?.[String(hour)];
    return typeof value === "number" && Number.isFinite(value) ? value : 0;
  });
  const max = Math.max(1, ...counts);
  const summary = counts
    .map((count, hour) => (count > 0 ? `${hour} 时 ${count} 条` : ""))
    .filter(Boolean)
    .join("，");

  return (
    <div
      className={styles.hours}
      role="img"
      aria-label={`24 小时发言分布：${summary || "窗口内无记录"}`}
    >
      <div className={styles.hourBars} aria-hidden="true">
        {counts.map((count, hour) => (
          <span className={styles.hourColumn} key={hour} title={`${hour} 时：${count} 条`}>
            <span
              className={styles.hourBar}
              style={{
                height: `${count > 0 ? Math.max(8, (count / max) * 100) : 0}%`,
              }}
            />
          </span>
        ))}
      </div>
      <div className={styles.hourAxis} aria-hidden="true">
        <span>0 时</span>
        <span>6 时</span>
        <span>12 时</span>
        <span>18 时</span>
        <span>23 时</span>
      </div>
    </div>
  );
}
