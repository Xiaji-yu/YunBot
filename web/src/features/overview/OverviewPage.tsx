import { useState, type ReactNode } from "react";
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { CountUp } from "../../components/CountUp";
import { PageHeader } from "../../components/PageHeader";
import { EmptyPanel, ErrorPanel, LoadingPanel } from "../../components/StateViews";
import type {
  OverviewBudget,
  OverviewPayload,
  PendingDecisions,
  RecentEvent,
  UsagePoint,
} from "../../lib/api/types";
import { MetricBars, MetricSparkline } from "./MetricSlot";
import { useOverviewQuery } from "./queries";
import { QuickSearch } from "./QuickSearch";
import { ShareBar, type ShareBarItem } from "./ShareBar";
import { TrendChart } from "./TrendChart";
import styles from "./OverviewPage.module.css";

type TrendDays = 7 | 15;
type BadgeTone = "success" | "warning" | "danger" | "info" | "neutral";

const numberFormatter = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 0 });
const dateTimeFormatter = new Intl.DateTimeFormat("zh-CN", {
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
});

function formatNumber(value: number | null | undefined) {
  return typeof value === "number" && Number.isFinite(value)
    ? numberFormatter.format(value)
    : "—";
}

const formatInteger = (value: number) => numberFormatter.format(value);

/** 整数指标才做 Count Up；非数字（缺失值）保持原样字符串「—」。 */
function countUpFor(value: number | null | undefined) {
  return typeof value === "number" && Number.isFinite(value)
    ? { value, format: formatInteger }
    : undefined;
}

function IntegerValue({ value }: { value: number | null | undefined }) {
  const countUp = countUpFor(value);
  return countUp ? <CountUp value={countUp.value} format={countUp.format} /> : <>{formatNumber(value)}</>;
}

function formatCost(value: number | null | undefined) {
  return typeof value === "number" && Number.isFinite(value) ? value.toFixed(4) : "—";
}

function formatTimestamp(seconds: number | null | undefined) {
  if (typeof seconds !== "number" || !Number.isFinite(seconds) || seconds <= 0) return "—";
  const date = new Date(seconds * 1_000);
  return Number.isNaN(date.getTime()) ? "—" : dateTimeFormatter.format(date);
}

function formatTimestampMs(milliseconds: number | null | undefined) {
  return typeof milliseconds === "number" && Number.isFinite(milliseconds)
    ? formatTimestamp(milliseconds / 1_000)
    : "—";
}

function formatScalar(value: unknown) {
  if (value === null || value === undefined) return "—";
  if (typeof value === "boolean") return value ? "true" : "false";
  return String(value);
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function numberStat(stats: Record<string, unknown>, key: string) {
  const value = stats[key];
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

export function OverviewPage() {
  const query = useOverviewQuery();
  const [trendDays, setTrendDays] = useState<TrendDays>(7);
  const data = query.data;
  const header = (
    <PageHeader
      code="01"
      title="运行总览"
      description="在工程图纸上核对运行状态、今日用量与待处理事项。"
      actions={
        <div className={styles.headerMeta}>
          <span className={styles.sync}>
            {data ? `更新于 ${formatTimestamp(data.generated_at)}` : "等待首次读取"}
          </span>
          <Button
            type="button"
            variant="primary"
            onClick={() => void query.refetch()}
            disabled={query.isFetching}
          >
            {query.isFetching ? "读取中…" : "刷新总览"}
          </Button>
        </div>
      }
    />
  );

  if (!data) {
    return (
      <div className={styles.page} data-testid="overview-page">
        {header}
        <QuickSearch />
        {query.isError ? (
          <ErrorPanel
            title="总览读取失败"
            message={query.error instanceof Error ? query.error.message : "无法读取总览，请稍后重试。"}
            onRetry={() => void query.refetch()}
          />
        ) : (
          <LoadingPanel label="正在读取运行总览" />
        )}
      </div>
    );
  }

  const payloadErrors = data.errors ?? [];

  return (
    <div className={styles.page} data-testid="overview-page">
      {header}

      {query.isError ? (
        <Alert tone="danger" title="自动刷新失败">
          当前显示上次成功读取的数据。
          {query.error instanceof Error ? ` ${query.error.message}` : ""}
        </Alert>
      ) : null}

      {payloadErrors.length ? (
        <Alert tone="danger" title={`部分运行数据不可用 · ${payloadErrors.length} 项`}>
          <ErrorList errors={payloadErrors} />
        </Alert>
      ) : null}

      <RuntimeStatus llm={data.llm} bots={data.bots ?? []} />
      <UsageSection
        budget={data.budget}
        days={trendDays}
        onDaysChange={setTrendDays}
      />
      <PendingSection pending={data.pending} />
      <RuntimeComponents data={data} />
      <RecentEvents events={data.recent_events ?? []} />
      <QuickSearch />
    </div>
  );
}

function SectionHeading({
  id,
  code,
  title,
  description,
  meta,
}: {
  id: string;
  code: string;
  title: string;
  description: string;
  meta?: ReactNode;
}) {
  return (
    <div className={styles.sectionHeading}>
      <span className={styles.sectionIndex} aria-hidden="true">{code}</span>
      <div className={styles.sectionCopy}>
        <h2 id={id}>{title}</h2>
        <p>{description}</p>
      </div>
      {meta ? <div className={styles.sectionMeta}>{meta}</div> : null}
    </div>
  );
}

function StatusBadge({ tone, children }: { tone: BadgeTone; children: ReactNode }) {
  return <span className={`${styles.badge} ${styles[tone]}`}>{children}</span>;
}

function Facts({ items }: { items: Array<[string, ReactNode]> }) {
  return (
    <dl className={styles.facts}>
      {items.map(([label, value]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

function ErrorList({ errors }: { errors: string[] }) {
  return (
    <ul className={styles.errorList}>
      {errors.map((error, index) => <li key={`${error}-${index}`}>{error}</li>)}
    </ul>
  );
}

function RuntimeStatus({
  llm,
  bots,
}: {
  llm: OverviewPayload["llm"];
  bots: OverviewPayload["bots"];
}) {
  const lineTone: BadgeTone = llm?.line === "fallback"
    ? "warning"
    : llm?.line === "primary"
      ? "success"
      : "neutral";
  const lineLabel = llm?.line === "primary"
    ? "主线路"
    : llm?.line === "fallback"
      ? "备用线路"
      : llm?.line
        ? `线路 · ${llm.line}`
        : "线路未知";

  return (
    <section className={styles.section} aria-labelledby="runtime-status-title">
      <SectionHeading
        id="runtime-status-title"
        code="01"
        title="运行链路"
        description="当前模型与 OneBot 连接状态"
      />
      <div className={styles.statusGrid}>
        <article className={styles.panel} aria-labelledby="llm-title">
          <div className={styles.panelHeader}>
            <div>
              <h3 id="llm-title">LLM 主备与线路</h3>
            </div>
            <StatusBadge tone={llm ? lineTone : "neutral"}>
              {llm ? lineLabel : "不可用"}
            </StatusBadge>
          </div>
          {llm ? (
            <>
              <strong className={styles.activeModel}>{llm.active || "—"}</strong>
              <p className={styles.caption}>当前生效模型</p>
              <details className={styles.routeDetails}>
                <summary>线路详情</summary>
                <Facts items={[
                  ["主模型", <code key="primary">{llm.primary || "未配置"}</code>],
                  ["备用模型", <code key="fallback">{llm.fallback || "未配置"}</code>],
                  ["调用链", llm.chain?.length ? llm.chain.join(" → ") : "未配置"],
                  ["模型池", llm.pool?.length ? llm.pool.join(" / ") : "未配置"],
                  ["默认模型", <code key="default">{llm.default || "未配置"}</code>],
                  ["配置来源", llm.source || "—"],
                  ...(llm.active_id ? [["当前 Provider", <code key="active-id">{llm.active_id}</code>] as [string, ReactNode]] : []),
                ]} />
              </details>
            </>
          ) : (
            <p className={styles.emptyText}>暂无模型状态</p>
          )}
        </article>

        <article className={styles.panel} aria-labelledby="bots-title">
          <div className={styles.panelHeader}>
            <div>
              <h3 id="bots-title">Bot 连接</h3>
            </div>
            <StatusBadge tone={bots.length ? "success" : "danger"}>
              {bots.length ? "在线" : "未连接"}
            </StatusBadge>
          </div>
          <div className={styles.botSummary}>
            <strong><IntegerValue value={bots.length} /></strong>
            <span>个已连接会话</span>
          </div>
          {bots.length ? (
            <ul className={styles.botList}>
              {bots.map((bot) => (
                <li key={bot.self_id}>
                  <code>{bot.self_id}</code>
                  <StatusBadge tone="success">已连接</StatusBadge>
                </li>
              ))}
            </ul>
          ) : (
            <p className={styles.emptyText}>尚未检测到 Bot 连接</p>
          )}
        </article>
      </div>
    </section>
  );
}

function UsageSection({
  budget,
  days,
  onDaysChange,
}: {
  budget: OverviewBudget | null;
  days: TrendDays;
  onDaysChange: (days: TrendDays) => void;
}) {
  return (
    <section className={styles.section} aria-labelledby="usage-title">
      <SectionHeading
        id="usage-title"
        code="02"
        title="用量与成本"
        description="今日配额、历史累计与近期用量趋势"
      />
      {budget ? (
        <>
          <UsageMetrics budget={budget} />
          <HistorySummary history={budget.history} />
          <TodayBreakdown today={budget.today} />
          <TrendPanel budget={budget} days={days} onDaysChange={onDaysChange} />
        </>
      ) : (
        <div className={styles.panel}>
          <EmptyPanel>预算数据不可用：今日 Token、请求、成本与趋势暂无数据。</EmptyPanel>
        </div>
      )}
    </section>
  );
}

function UsageMetrics({ budget }: { budget: OverviewBudget }) {
  const today = budget.today;
  const used = today.total ?? 0;
  const limit = budget.daily_tokens ?? 0;
  const hasLimit = limit > 0;
  const percent = hasLimit ? Math.min(100, Math.max(0, (used / limit) * 100)) : 0;
  const isOver = hasLimit && used >= limit;
  const requests = today.chat_requests + today.embedding_requests;
  // 插槽只画近 7 天；序列为空或只有一天时不画图形，插槽仍是等高空占位。
  const recent = (budget.series ?? []).slice(-7);
  const tokenSeries = recent.map((point) => point.total);
  const requestSeries = recent.map((point) => point.chat_requests + point.embedding_requests);

  return (
    <div className={styles.metricGrid}>
      <MetricCard
        code="TOKENS"
        label="今日 Token"
        value={formatNumber(today.total)}
        countUp={countUpFor(today.total)}
        detail={`对话 ${formatNumber(today.total)} · Prompt ${formatNumber(today.prompt)} · Completion ${formatNumber(today.completion)}`}
        subDetail={`Embedding ${formatNumber(today.embedding_tokens)} · 缓存读取 ${formatNumber(today.cache_read_tokens)}`}
        slot={tokenSeries.length >= 2 ? <MetricSparkline values={tokenSeries} /> : null}
      />
      <MetricCard
        code="REQUESTS"
        label="今日请求"
        value={formatNumber(requests)}
        countUp={countUpFor(requests)}
        detail={`对话 ${formatNumber(today.chat_requests)} · Embedding ${formatNumber(today.embedding_requests)}`}
        subDetail={`缓存上报请求 ${formatNumber(today.cache_reported_requests)}`}
        slot={requestSeries.length >= 2 ? <MetricBars values={requestSeries} /> : null}
      />
      <MetricCard
        code="COST"
        label="今日成本（估算）"
        value={formatCost(budget.cost_today)}
        detail="按当前配置的模型单价估算"
        subDetail="仅作运行观察，不替代账单"
      />
      <MetricCard
        code="LIMIT"
        label="每日 Token 限额"
        value={hasLimit ? formatNumber(limit) : "不限"}
        countUp={hasLimit ? countUpFor(limit) : undefined}
        detail={hasLimit ? `已用 ${formatNumber(used)} · ${Math.round(percent)}%` : "未设置每日 Token 上限"}
        subDetail={budget.enforce ? "硬闸 · 超限拦截" : "软闸 · 仅告警"}
        tone={isOver ? "danger" : undefined}
        slot={hasLimit ? (
          <div
            className={`${styles.progress} ${isOver ? styles.progressDanger : ""}`}
            role="progressbar"
            aria-label="今日 Token 限额使用"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={Math.round(percent)}
            aria-valuetext={`${formatNumber(used)} / ${formatNumber(limit)} Token`}
          >
            <span style={{ width: `${percent}%` }} />
          </div>
        ) : null}
      />
    </div>
  );
}

function HistorySummary({ history }: { history: OverviewBudget["history"] }) {
  return (
    <div className={styles.panel}>
      <div className={styles.panelHeader}>
        <div>
          <span className="mono">BUDGET / HISTORY</span>
          <h3>历史累计</h3>
        </div>
      </div>
      {history ? (
        <dl className={styles.historySummary} aria-label="历史累计用量">
          <div><dt>累计 Token</dt><dd><IntegerValue value={history.total} /></dd></div>
          <div><dt>Prompt</dt><dd><IntegerValue value={history.prompt} /></dd></div>
          <div><dt>Completion</dt><dd><IntegerValue value={history.completion} /></dd></div>
          <div><dt>Embedding Token</dt><dd><IntegerValue value={history.embedding_tokens} /></dd></div>
          <div><dt>对话请求</dt><dd><IntegerValue value={history.chat_requests} /></dd></div>
        </dl>
      ) : (
        <p className={styles.emptyText}>历史累计预算暂不可用</p>
      )}
    </div>
  );
}

function bucketTotal(bucket: { prompt: number; completion: number; requests: number }) {
  return bucket.prompt + bucket.completion;
}

/** 洞察文案：取排序后第一项（占比最大），分母是本面板各项之和，与堆叠条最宽段的 title 百分比一致。 */
function shareInsight(items: ShareBarItem[]) {
  // 与 ShareBar 同口径：非有限值与非正数按 0 计，分母为 0 时不渲染洞察。
  const values = items.map((item) => (
    Number.isFinite(item.value) && item.value > 0 ? item.value : 0
  ));
  const total = values.reduce((sum, value) => sum + value, 0);
  if (!items.length || total <= 0) return null;
  return `${items[0].label} 占今日 Token 的 ${((values[0] / total) * 100).toFixed(1)}%`;
}

function TodayBreakdown({ today }: { today: OverviewBudget["today"] }) {
  const models = Object.entries(today.by_model ?? {})
    .sort((left, right) => bucketTotal(right[1]) - bucketTotal(left[1]) || left[0].localeCompare(right[0]));
  const routes = Object.entries(today.by_route ?? {})
    .sort((left, right) => bucketTotal(right[1]) - bucketTotal(left[1]) || left[0].localeCompare(right[0]));
  const modelItems: ShareBarItem[] = models.map(([name, bucket]) => ({
    label: name || "—",
    value: bucketTotal(bucket),
  }));
  const routeItems: ShareBarItem[] = routes.map(([name, bucket]) => ({
    label: name || "—",
    value: bucketTotal(bucket),
  }));
  const modelInsight = shareInsight(modelItems);
  const routeInsight = shareInsight(routeItems);

  return (
    <div className={styles.breakdownGrid}>
      <div className={styles.panel}>
        <div className={styles.panelHeader}>
          <div>
            <span className="mono">TODAY / MODELS</span>
            <h3>今日按模型</h3>
          </div>
          <StatusBadge tone={models.length ? "info" : "neutral"}>{formatNumber(models.length)} 项</StatusBadge>
        </div>
        {models.length ? (
          <>
            <ShareBar items={modelItems} ariaLabel="今日按模型 Token 占比" />
            <div className={styles.tableWrap}>
              <table className={styles.trendTable}>
                <caption className="visually-hidden">今日按模型用量</caption>
                <thead>
                  <tr>
                    <th scope="col">模型</th>
                    <th scope="col" className={styles.numeric}>Prompt</th>
                    <th scope="col" className={styles.numeric}>Completion</th>
                    <th scope="col" className={styles.numeric}>请求</th>
                  </tr>
                </thead>
                <tbody>
                  {models.map(([name, bucket]) => (
                    <tr key={name}>
                      <td><code>{name || "—"}</code></td>
                      <td className={styles.numeric}>{formatNumber(bucket.prompt)}</td>
                      <td className={styles.numeric}>{formatNumber(bucket.completion)}</td>
                      <td className={styles.numeric}>{formatNumber(bucket.requests)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {modelInsight ? <p className={styles.insight}>{modelInsight}</p> : null}
          </>
        ) : (
          <p className={styles.emptyText}>今日暂无调用</p>
        )}
      </div>
      <div className={styles.panel}>
        <div className={styles.panelHeader}>
          <div>
            <span className="mono">TODAY / ROUTES</span>
            <h3>今日按路由</h3>
          </div>
          <StatusBadge tone={routes.length ? "info" : "neutral"}>{formatNumber(routes.length)} 项</StatusBadge>
        </div>
        {routes.length ? (
          <>
            <ShareBar items={routeItems} ariaLabel="今日按路由 Token 占比" />
            <div className={styles.tableWrap}>
              <table className={styles.trendTable}>
                <caption className="visually-hidden">今日按路由用量</caption>
                <thead>
                  <tr>
                    <th scope="col">路由</th>
                    <th scope="col" className={styles.numeric}>Token</th>
                    <th scope="col" className={styles.numeric}>请求</th>
                  </tr>
                </thead>
                <tbody>
                  {routes.map(([name, bucket]) => (
                    <tr key={name}>
                      <td><code>{name || "—"}</code></td>
                      <td className={styles.numeric}>{formatNumber(bucketTotal(bucket))}</td>
                      <td className={styles.numeric}>{formatNumber(bucket.requests)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {routeInsight ? <p className={styles.insight}>{routeInsight}</p> : null}
          </>
        ) : (
          <p className={styles.emptyText}>今日暂无调用</p>
        )}
      </div>
    </div>
  );
}

function MetricCard({
  code,
  label,
  value,
  detail,
  subDetail,
  tone,
  slot,
  countUp,
}: {
  code: string;
  label: string;
  value: string;
  detail: string;
  subDetail: string;
  tone?: "danger";
  slot?: ReactNode;
  countUp?: { value: number; format: (value: number) => string };
}) {
  return (
    <article className={styles.metricTray}>
      <article className={`${styles.metric} ${tone ? styles.metricDanger : ""}`}>
        <div className={styles.metricHeading}>
          <span className="mono">{code}</span>
          <h3>{label}</h3>
        </div>
        <strong className={styles.metricValue}>
          {countUp ? <CountUp value={countUp.value} format={countUp.format} /> : value}
        </strong>
        <div className={styles.metricSlot}>{slot}</div>
        <p>{detail}</p>
        <small>{subDetail}</small>
      </article>
    </article>
  );
}

function TrendPanel({
  budget,
  days,
  onDaysChange,
}: {
  budget: OverviewBudget;
  days: TrendDays;
  onDaysChange: (days: TrendDays) => void;
}) {
  const points = (budget.series ?? []).slice(-days);
  const totalTokens = points.reduce((sum, point) => sum + point.total, 0);
  const totalRequests = points.reduce(
    (sum, point) => sum + point.chat_requests + point.embedding_requests,
    0,
  );
  const peakTokens = Math.max(0, ...points.map((point) => point.total));

  return (
    <div className={styles.panel}>
      <div className={styles.panelHeader}>
        <div>
          <span className="mono">SERIES / {days}D</span>
          <h3>用量趋势</h3>
        </div>
        <div className={styles.chartHead}>
          <ul className={styles.chartLegend}>
            <li data-series="prompt">Prompt</li>
            <li data-series="completion">Completion</li>
          </ul>
          <div className={styles.segmented} role="group" aria-label="趋势范围">
            <button
              type="button"
              aria-pressed={days === 7}
              onClick={() => onDaysChange(7)}
            >
              7 天
            </button>
            <button
              type="button"
              aria-pressed={days === 15}
              onClick={() => onDaysChange(15)}
            >
              15 天
            </button>
          </div>
        </div>
      </div>

      {points.length ? (
        <>
          <dl className={styles.trendSummary}>
            <div><dt>Token 合计</dt><dd><IntegerValue value={totalTokens} /></dd></div>
            <div><dt>请求合计</dt><dd><IntegerValue value={totalRequests} /></dd></div>
            <div><dt>单日峰值</dt><dd><IntegerValue value={peakTokens} /></dd></div>
          </dl>
          {/* key={days}：切换范围时重挂载，丢弃上一档残留的提示框选中项。 */}
          <TrendChart key={days} points={points} />
          <div className={styles.tableWrap}>
            <table className={styles.trendTable}>
              <caption className="visually-hidden">近 {days} 天每日 Token 与请求数</caption>
              <thead>
                <tr>
                  <th scope="col">日期</th>
                  <th scope="col">Token</th>
                  <th scope="col">请求</th>
                </tr>
              </thead>
              <tbody>
                {points.map((point) => <TrendRow key={point.date} point={point} />)}
              </tbody>
            </table>
          </div>
        </>
      ) : (
        <EmptyPanel>暂无趋势数据</EmptyPanel>
      )}
    </div>
  );
}

function TrendRow({ point }: { point: UsagePoint }) {
  return (
    <tr>
      <td><time>{point.date || "—"}</time></td>
      <td className={styles.numeric}>{formatNumber(point.total)}</td>
      <td className={styles.numeric}>
        {formatNumber(point.chat_requests)}
        <small>{formatNumber(point.embedding_requests)} 嵌入</small>
      </td>
    </tr>
  );
}

function PendingSection({ pending }: { pending: PendingDecisions | null }) {
  return (
    <section className={styles.section} aria-labelledby="pending-title">
      <SectionHeading
        id="pending-title"
        code="03"
        title="待处理事项"
        description="只展示发生了但没有结论的事项；页面不会触发补发或重跑。"
      />
      {pending ? <PendingContent pending={pending} /> : (
        <div className={styles.panel}>
          <EmptyPanel>待处理事项暂不可用</EmptyPanel>
        </div>
      )}
    </section>
  );
}

function PendingContent({ pending }: { pending: PendingDecisions }) {
  const outbox = pending.outbox_uncertain ?? [];
  const blockedTargets = pending.budget_blocked
    ? Object.entries(pending.budget_blocked.targets ?? {}).sort(
      (left, right) => right[1].total - left[1].total,
    )
    : [];
  const jobs = pending.one_shot_jobs ?? [];
  const jobErrors = pending.one_shot_jobs_errors ?? 0;
  const jobTotal = pending.one_shot_jobs_total ?? jobs.length;
  const pendingErrors = pending.errors ?? [];
  const pendingCount = outbox.length + blockedTargets.length + jobTotal + jobErrors;
  const hasIssues = pendingCount > 0 || pendingErrors.length > 0;

  return (
    <>
      {pendingErrors.length ? (
        <Alert tone="warning" title={`部分待处理状态读取失败 · ${pendingErrors.length} 项`}>
          <ErrorList errors={pendingErrors} />
        </Alert>
      ) : null}

      <div className={styles.pendingSummary}>
        <div>
          <span>出站结果不确定</span>
          <strong><IntegerValue value={outbox.length} /></strong>
        </div>
        <div>
          <span>预算拦截目标</span>
          <strong>
            <IntegerValue value={pending.budget_blocked ? blockedTargets.length : null} />
          </strong>
        </div>
        <div>
          <span>一次性任务</span>
          <strong><IntegerValue value={jobTotal} /></strong>
        </div>
      </div>

      {outbox.length ? (
        <Alert tone="danger" title={`出站悬空投递 · ${outbox.length} 条`}>
          <p className={styles.safetyNote}>
            结果不确定，绝不自动重发。请先确认是否送达，再决定是否手动补发。
          </p>
          <ul className={styles.detailList}>
            {outbox.map((entry, index) => (
              <li key={`${entry.ref || entry.target}-${index}`}>
                <div className={styles.detailHeading}>
                  <code>{entry.target || "未知目标"}</code>
                  <span>{entry.ref || "无引用"}</span>
                </div>
                <p>
                  {formatTimestamp(entry.ts)} · {entry.outcome || "uncertain"}
                  {entry.detail ? ` · ${entry.detail}` : ""}
                </p>
              </li>
            ))}
          </ul>
        </Alert>
      ) : null}

      {blockedTargets.length && pending.budget_blocked ? (
        <Alert tone="warning" title="主动投递被预算拦截">
          <p>
            每日上限 {formatNumber(pending.budget_blocked.limit)}；已拦下的投递不会自动补发。
          </p>
          <ul className={styles.detailList}>
            {blockedTargets.map(([target, value]) => (
              <li key={target}>
                <div className={styles.detailHeading}>
                  <code>{target}</code>
                  <strong>{formatNumber(value.total)}</strong>
                </div>
                <p>
                  {Object.entries(value)
                    .filter(([key]) => key !== "total")
                    .map(([key, count]) => `${key} ${formatNumber(count)}`)
                    .join(" · ") || "无分类明细"}
                </p>
              </li>
            ))}
          </ul>
        </Alert>
      ) : null}

      {jobs.length || jobErrors ? (
        <div className={styles.panel}>
          <div className={styles.panelHeader}>
            <div>
              <span className="mono">ONE-SHOT / JOBS</span>
              <h3>待处理的一次性任务</h3>
            </div>
            <StatusBadge tone={jobs.length ? "warning" : "neutral"}>
              {formatNumber(jobTotal)} 个
            </StatusBadge>
          </div>
          {jobErrors ? (
            <Alert tone="warning" title="一次性任务配置异常">
              jobs.json 中有 {formatNumber(jobErrors)} 条无法解析，相关任务不会运行。
            </Alert>
          ) : null}
          {jobs.length ? (
            <>
              <ul className={styles.jobList}>
                {jobs.map((job) => (
                  <li key={job.id}>
                    <div className={styles.detailHeading}>
                      <strong>{job.name || job.id}</strong>
                      <StatusBadge tone={job.overdue ? "danger" : "warning"}>
                        {job.overdue ? "已过期" : job.last_status || "待运行"}
                      </StatusBadge>
                    </div>
                    <dl className={styles.jobFacts}>
                      <div><dt>任务 ID</dt><dd><code>{job.id}</code></dd></div>
                      <div><dt>目标</dt><dd><code>{job.to}</code></dd></div>
                      <div><dt>Cron</dt><dd><code>{job.cron}</code></dd></div>
                      <div><dt>时区</dt><dd>{job.tz || "—"}</dd></div>
                      <div><dt>下次运行</dt><dd>{formatTimestampMs(job.next_run_at_ms)}</dd></div>
                      <div><dt>最近状态</dt><dd>{job.last_status || "—"}</dd></div>
                    </dl>
                  </li>
                ))}
              </ul>
              {jobTotal > jobs.length ? (
                <p className={styles.caption}>显示 {jobs.length} / {jobTotal} 个任务</p>
              ) : null}
            </>
          ) : (
            <p className={styles.emptyText}>没有待处理的一次性任务</p>
          )}
        </div>
      ) : null}

      {!hasIssues ? (
        <div className={styles.panel}>
          <EmptyPanel>当前没有待处理事项</EmptyPanel>
        </div>
      ) : null}
    </>
  );
}

function RuntimeComponents({ data }: { data: OverviewPayload }) {
  const skills = data.skills ?? [];
  const publicCount = skills.filter((skill) => skill.permission === "public").length;
  const kbDescription = data.kb && isRecord(data.kb.describe) ? data.kb.describe : null;
  const kbEnabled = kbDescription && typeof kbDescription.enabled === "boolean"
    ? kbDescription.enabled
    : null;
  const kbFacts: Array<[string, ReactNode]> = [];

  if (data.kb) {
    if (kbEnabled !== null) {
      kbFacts.push(["状态", <StatusBadge key="kb-status" tone={kbEnabled ? "success" : "neutral"}>{kbEnabled ? "启用" : "关闭"}</StatusBadge>]);
    }
    kbFacts.push(["文档块", formatNumber(numberStat(data.kb.stats, "chunks"))]);
    kbFacts.push(["来源数", formatNumber(numberStat(data.kb.stats, "sources"))]);
    if (kbDescription?.top_k !== undefined) {
      kbFacts.push(["Top K", formatScalar(kbDescription.top_k)]);
    }
    if (kbDescription?.threshold !== undefined) {
      kbFacts.push(["阈值", formatScalar(kbDescription.threshold)]);
    }
    if (kbDescription?.embedding !== undefined) {
      kbFacts.push(["向量", formatScalar(kbDescription.embedding)]);
    }
    if (kbDescription?.digest_cron !== undefined) {
      kbFacts.push(["蒸馏周期", <code key="kb-cron">{formatScalar(kbDescription.digest_cron)}</code>]);
    }
  }

  return (
    <section className={styles.section} aria-labelledby="components-title">
      <SectionHeading
        id="components-title"
        code="04"
        title="运行组件"
        description="技能、人格、知识库与运行时开关的当前快照。"
      />
      <div className={styles.componentGrid}>
        <article className={styles.panel} aria-labelledby="skills-title">
          <div className={styles.panelHeader}>
            <div>
              <span className="mono">SKILLS / REGISTRY</span>
              <h3 id="skills-title">技能</h3>
            </div>
            <StatusBadge tone={skills.length ? "info" : "neutral"}>
              {formatNumber(skills.length)} 项
            </StatusBadge>
          </div>
          {skills.length ? (
            <>
              <p className={styles.caption}>
                public {formatNumber(publicCount)} · 其他 {formatNumber(skills.length - publicCount)}
              </p>
              <ul className={styles.skillList}>
                {skills.map((skill) => (
                  <li key={skill.name}>
                    <code>{skill.name}</code>
                    <span>{skill.permission || "未标注权限"}</span>
                  </li>
                ))}
              </ul>
            </>
          ) : (
            <p className={styles.emptyText}>暂无已注册技能</p>
          )}
        </article>

        <article className={styles.panel} aria-labelledby="persona-title">
          <div className={styles.panelHeader}>
            <div>
              <span className="mono">PERSONA / MEMORY</span>
              <h3 id="persona-title">人格与记忆</h3>
            </div>
          </div>
          <Facts
            items={[
              ["默认人格", data.persona_default || "未设置默认人格"],
              ["记忆后端", data.memory_backend ? <code key="memory">{data.memory_backend}</code> : "未初始化"],
            ]}
          />
        </article>

        <article className={styles.panel} aria-labelledby="kb-title">
          <div className={styles.panelHeader}>
            <div>
              <span className="mono">KNOWLEDGE / BASE</span>
              <h3 id="kb-title">知识库</h3>
            </div>
            {data.kb ? (
              <StatusBadge tone={kbEnabled === false ? "neutral" : "success"}>
                {kbEnabled === null ? "已连接" : kbEnabled ? "启用" : "关闭"}
              </StatusBadge>
            ) : (
              <StatusBadge tone="neutral">不可用</StatusBadge>
            )}
          </div>
          {data.kb ? (
            <>
              {kbFacts.length ? <Facts items={kbFacts} /> : null}
              {typeof data.kb.describe === "string" && data.kb.describe ? (
                <p className={styles.note}>{data.kb.describe}</p>
              ) : null}
              {!kbFacts.length && typeof data.kb.describe !== "string" ? (
                <p className={styles.emptyText}>暂无知识库统计</p>
              ) : null}
            </>
          ) : (
            <p className={styles.emptyText}>知识库不可用</p>
          )}
        </article>

        <article className={styles.panel} aria-labelledby="flags-title">
          <div className={styles.panelHeader}>
            <div>
              <span className="mono">RUNTIME / FLAGS</span>
              <h3 id="flags-title">运行时开关</h3>
            </div>
          </div>
          {data.flags ? (
            <Facts
              items={[
                ["群上下文", <StatusBadge key="group-context" tone={data.flags.group_context ? "success" : "neutral"}>{data.flags.group_context ? "开启" : "关闭"}</StatusBadge>],
                ["Vision", <StatusBadge key="vision" tone={data.flags.vision ? "success" : "neutral"}>{data.flags.vision ? "开启" : "关闭"}</StatusBadge>],
              ]}
            />
          ) : (
            <p className={styles.emptyText}>运行时开关不可用</p>
          )}
        </article>
      </div>
    </section>
  );
}

function RecentEvents({ events }: { events: RecentEvent[] }) {
  return (
    <section className={styles.section} aria-labelledby="events-title">
      <SectionHeading
        id="events-title"
        code="05"
        title="最近事件"
        description="进程内诊断事件按最新在前排列，不包含消息正文。"
        meta={events.length ? <StatusBadge tone="neutral">{formatNumber(events.length)} 条</StatusBadge> : undefined}
      />
      <div className={styles.panel}>
        {events.length ? (
          <ol className={styles.eventList} aria-label="最近事件，最新在前">
            {events.map((event, index) => (
              <li key={`${event.ts}-${event.kind}-${index}`}>
                <time className={styles.eventTime}>{formatTimestamp(event.ts)}</time>
                <div className={styles.eventBody}>
                  <code className={styles.eventKind}>{event.kind || "unknown"}</code>
                  <EventDetails event={event} />
                </div>
              </li>
            ))}
          </ol>
        ) : (
          <EmptyPanel>暂无最近事件</EmptyPanel>
        )}
      </div>
    </section>
  );
}

function EventDetails({ event }: { event: RecentEvent }) {
  const details = Object.entries(event).filter(([key]) => key !== "ts" && key !== "kind");
  if (!details.length) return <p className={styles.caption}>无附加字段</p>;

  return (
    <dl className={styles.eventDetails}>
      {details.map(([key, value]) => (
        <div key={key}>
          <dt>{key}</dt>
          <dd>{formatScalar(value)}</dd>
        </div>
      ))}
    </dl>
  );
}
