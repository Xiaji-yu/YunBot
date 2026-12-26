import { useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { Drawer } from "../../components/Drawer";
import { PageHeader } from "../../components/PageHeader";
import { EmptyPanel, ErrorPanel, LoadingPanel } from "../../components/StateViews";
import type { MemoryItemResponse, MemoryPoint } from "./api";
import {
  KIND_FILTERS,
  PAGE_SIZE,
  TIER_META,
  clusterLabel,
  formatTimestamp,
  isMemoryPoint,
  kindForTier,
  pointClusterKey,
  pointId,
  pointKey,
  type KindFilter,
} from "./model";
import { useMemoryItemQuery, useMemoryNebulaQuery } from "./queries";
import styles from "./MemoryPage.module.css";

const numberFormatter = new Intl.NumberFormat("zh-CN");

function formatNumber(value: number) {
  return numberFormatter.format(value);
}

function hasValue(value: unknown) {
  if (value === null || value === undefined) return false;
  if (typeof value === "string") return value.trim().length > 0;
  if (Array.isArray(value)) return value.length > 0;
  if (typeof value === "object") return Object.keys(value).length > 0;
  return true;
}

function formatDetailValue(value: unknown): string {
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  try {
    return JSON.stringify(value, null, 2) ?? "—";
  } catch {
    return "内容格式无法显示。";
  }
}

function DetailBlock({ label, value }: { label: string; value: unknown }) {
  if (!hasValue(value)) return null;
  const formatted = label === "创建时间" && typeof value === "number"
    ? formatTimestamp(value)
    : formatDetailValue(value);
  return (
    <section className={styles.detailBlock}>
      <h3>{label}</h3>
      {typeof value === "string" || typeof value === "number" || typeof value === "boolean" ? (
        <p className={styles.detailText}>{formatted}</p>
      ) : (
        <pre className={styles.detailJson}>{formatted}</pre>
      )}
    </section>
  );
}

function DetailCountBlock({ label, value }: { label: string; value: unknown }) {
  const count = typeof value === "number" && Number.isFinite(value)
    ? value
    : Array.isArray(value)
      ? value.length
      : null;
  if (count === null) return null;
  return (
    <section className={styles.detailBlock}>
      <h3>{label}</h3>
      <p className={styles.detailText}>{formatNumber(count)}</p>
    </section>
  );
}

function DetailDisclosure({ label, value }: { label: string; value: unknown }) {
  if (!hasValue(value)) return null;
  return (
    <details className={styles.disclosure}>
      <summary>{label}</summary>
      <pre className={styles.detailJson}>{formatDetailValue(value)}</pre>
    </details>
  );
}

function DetailFields({ detail }: { detail: MemoryItemResponse }) {
  const textFields = [
    ["content", "内容"],
    ["summary", "摘要"],
    ["chunk", "知识片段"],
    ["text", "正文"],
    ["body", "内容"],
    ["persona", "用户画像"],
  ] as const;
  const metaFields = [
    ["title", "标题"],
    ["source", "来源"],
    ["source_id", "来源编号"],
    ["scope", "范围"],
    ["created_at", "创建时间"],
    ["user_label", "用户标记"],
    ["chat_count", "会话数量"],
  ] as const;
  const countFields = [
    ["messages", "消息记录"],
    ["facts", "关联事实"],
    ["sessions", "关联会话"],
  ] as const;
  const structuredFields = [
    ["recent", "最近消息"],
    ["persona_growth", "画像成长"],
  ] as const;

  return (
    <div className={styles.detailFields}>
      {textFields.map(([key, label]) => (
        <DetailBlock key={key} label={label} value={detail[key]} />
      ))}
      {metaFields.map(([key, label]) => (
        <DetailBlock key={key} label={label} value={detail[key]} />
      ))}
      {countFields.map(([key, label]) => (
        <DetailCountBlock key={key} label={label} value={detail[key]} />
      ))}
      {structuredFields.map(([key, label]) => (
        <DetailDisclosure key={key} label={label} value={detail[key]} />
      ))}
    </div>
  );
}

function MemoryDetailDrawer({
  point,
  onClose,
}: {
  point: MemoryPoint | null;
  onClose: () => void;
}) {
  const detail = useMemoryItemQuery(point);
  if (!point) return null;

  const tier = point[3];
  const meta = TIER_META[tier];
  const kind = kindForTier(tier);

  return (
    <Drawer
      open
      title={kind ? `${meta.label}详情` : "时间轨道详情"}
      eyebrow={`MEMORY / ${meta.code}`}
      closeLabel="关闭记忆详情"
      size="wide"
      onClose={onClose}
    >
      <dl className={styles.detailMeta}>
        <div>
          <dt>类型</dt>
          <dd>{meta.label}</dd>
        </div>
        <div>
          <dt>编号</dt>
          <dd className="mono">{pointId(point)}</dd>
        </div>
      </dl>

      {!kind ? (
        <EmptyPanel
          title="时间轨道是布局索引"
          description="它只表示记忆在时间轴上的位置，没有可读取的单条正文。"
        />
      ) : detail.isPending ? (
        <LoadingPanel label={`正在读取${meta.label}详情`} />
      ) : detail.data ? (
        <>
          {detail.isError ? (
            <Alert tone="danger" title="详情刷新失败">
              当前显示上次成功读取的内容，请关闭后重试。
            </Alert>
          ) : null}
          {detail.isFetching ? <p role="status">正在重新读取详情…</p> : null}
          <DetailFields detail={detail.data} />
        </>
      ) : detail.isError ? (
        <ErrorPanel
          title="记忆详情读取失败"
          message="详情暂时不可用。请检查连接后重新读取。"
          onRetry={() => void detail.refetch()}
        />
      ) : null}
    </Drawer>
  );
}

function kindFromParam(value: string | null): KindFilter {
  return KIND_FILTERS.find((filter) => filter.value === value)?.value ?? "all";
}

export function MemoryPage() {
  const nebula = useMemoryNebulaQuery();
  const [searchParams, setSearchParams] = useSearchParams();
  const kindFilter = kindFromParam(searchParams.get("kind"));
  const requestedCluster = searchParams.get("cluster");
  const [search, setSearch] = useState("");
  const [visibleCount, setVisibleCount] = useState(PAGE_SIZE);
  const [selected, setSelected] = useState<MemoryPoint | null>(null);

  const points = useMemo(
    () => (nebula.data?.points ?? []).filter(isMemoryPoint),
    [nebula.data],
  );

  const counts = useMemo(() => {
    const next: Record<KindFilter, number> = {
      all: points.length,
      fact: 0,
      session: 0,
      user: 0,
      kb: 0,
      timeline: 0,
    };
    for (const point of points) {
      const kind = kindForTier(point[3]);
      if (kind) next[kind] += 1;
      else next.timeline += 1;
    }
    return next;
  }, [points]);

  const kindPoints = useMemo(
    () => points.filter((point) => {
      if (kindFilter === "all") return true;
      if (kindFilter === "timeline") return point[3] === 4;
      return kindForTier(point[3]) === kindFilter;
    }),
    [kindFilter, points],
  );

  const clusterOptions = useMemo(() => {
    const options = new Map<string, { key: string; label: string; tier: number; index: number }>();
    for (const point of kindPoints) {
      const key = pointClusterKey(point);
      if (!options.has(key)) {
        options.set(key, {
          key,
          label: clusterLabel(nebula.data?.clusters ?? [], point[3], point[4]),
          tier: point[3],
          index: point[4],
        });
      }
    }
    return [...options.values()].sort((left, right) => left.tier - right.tier || left.index - right.index);
  }, [kindPoints, nebula.data?.clusters]);

  const clusterFilter = requestedCluster &&
    /^[0-4]:\d+$/.test(requestedCluster) &&
    clusterOptions.some((option) => option.key === requestedCluster)
    ? requestedCluster
    : "all";

  const filteredPoints = useMemo(() => {
    const needle = search.trim().toLocaleLowerCase("zh-CN");
    return kindPoints.filter((point) => {
      if (clusterFilter !== "all" && pointClusterKey(point) !== clusterFilter) return false;
      if (!needle) return true;
      const cluster = clusterLabel(nebula.data?.clusters ?? [], point[3], point[4]);
      return [
        pointId(point),
        TIER_META[point[3]].label,
        cluster,
      ].some((value) => value.toLocaleLowerCase("zh-CN").includes(needle));
    });
  }, [clusterFilter, kindPoints, nebula.data?.clusters, search]);

  const timelineOrdinals = useMemo(() => {
    const counts = new Map<string, number>();
    const ordinals = new Map<string, number>();
    for (const point of points) {
      if (point[3] !== 4) continue;
      const cluster = pointClusterKey(point);
      const ordinal = (counts.get(cluster) ?? 0) + 1;
      counts.set(cluster, ordinal);
      ordinals.set(pointKey(point), ordinal);
    }
    return ordinals;
  }, [points]);

  const visiblePoints = filteredPoints.slice(0, visibleCount);
  const canLoadMore = visibleCount < filteredPoints.length;

  function refreshIndex() {
    setSelected(null);
    setVisibleCount(PAGE_SIZE);
    nebula.refresh();
  }

  function updateFilters(kind: KindFilter, cluster: string) {
    const next = new URLSearchParams(searchParams);
    if (kind === "all") next.delete("kind");
    else next.set("kind", kind);
    if (cluster === "all") next.delete("cluster");
    else next.set("cluster", cluster);
    setSearchParams(next);
    setVisibleCount(PAGE_SIZE);
  }

  function changeKind(value: KindFilter) {
    updateFilters(value, "all");
  }

  function changeCluster(value: string) {
    updateFilters(kindFilter, value);
  }

  function changeSearch(value: string) {
    setSearch(value);
    setVisibleCount(PAGE_SIZE);
  }

  function clearFilters() {
    const next = new URLSearchParams(searchParams);
    next.delete("kind");
    next.delete("cluster");
    setSearchParams(next);
    setSearch("");
    setVisibleCount(PAGE_SIZE);
  }

  const header = (
    <PageHeader
      code="09"
      title="记忆星云"
      description="只读浏览事实、知识、会话摘要、用户画像与时间轨道；正文仅在打开详情时读取。"
      actions={(
        <Button variant="secondary" onClick={refreshIndex} disabled={nebula.isFetching}>
          {nebula.isFetching ? "正在刷新…" : "刷新索引"}
        </Button>
      )}
    />
  );

  const readOnlyNotice = (
    <Alert tone="warning" title="记忆管理当前只读">
      本页只展示抽样索引，不提供编辑、删除或批量操作。删除会造成不可逆的信息丢失，并影响检索与后续回答；
      启用写操作前必须补齐后端版本校验、两段确认、审计、备份与恢复契约。
    </Alert>
  );

  if (!nebula.data && nebula.isPending) {
    return (
      <div className={styles.page}>
        {header}
        {readOnlyNotice}
        <LoadingPanel label="正在读取记忆索引" />
      </div>
    );
  }

  if (!nebula.data && nebula.isError) {
    return (
      <div className={styles.page}>
        {header}
        {readOnlyNotice}
        <ErrorPanel
          title="记忆索引读取失败"
          message="记忆索引暂时不可用。请检查连接后重新读取。"
          onRetry={refreshIndex}
        />
      </div>
    );
  }

  const data = nebula.data;
  if (!data) return null;
  const errors = Array.isArray(data.errors) ? data.errors : [];

  return (
    <div className={styles.page}>
      {header}
      {readOnlyNotice}

      {errors.length ? (
        <Alert tone="warning" title="部分记忆数据不可用">
          {errors.join("；")}
        </Alert>
      ) : null}
      {nebula.isError ? (
        <Alert tone="danger" title="索引刷新失败">
          当前显示上次成功读取的索引。
          <Button variant="ghost" onClick={refreshIndex}>重新读取</Button>
        </Alert>
      ) : null}

      <div className={styles.meta} aria-label="索引状态">
        <span>生成于 {formatTimestamp(data.generated_at)}</span>
        <span>缓存 {data.cache_ttl}s</span>
        <span>当前抽样 {formatNumber(points.length)} 点</span>
      </div>

      <section className={styles.section} aria-labelledby="memory-index-title">
        <div className={styles.sectionHeading}>
          <div>
            <span className="mono">MEMORY INDEX</span>
            <h2 id="memory-index-title">事实与摘要索引</h2>
            <p>按类型或聚类缩小范围；搜索仅匹配编号、类型与聚类名，不读取或保留详情正文。</p>
          </div>
          <span className={styles.count}>{formatNumber(filteredPoints.length)} / {formatNumber(points.length)}</span>
        </div>

        <div className={styles.filters}>
          <div className={styles.kindFilters} role="group" aria-label="按记忆类型筛选">
            {KIND_FILTERS.map((filter) => (
              <button
                key={filter.value}
                type="button"
                className={styles.filterButton}
                aria-pressed={kindFilter === filter.value}
                onClick={() => changeKind(filter.value)}
              >
                {filter.label} {formatNumber(counts[filter.value])}
              </button>
            ))}
          </div>

          <div className={styles.filterRow}>
            <label className={styles.searchLabel} htmlFor="memory-search">搜索</label>
            <input
              id="memory-search"
              className={styles.searchInput}
              type="search"
              value={search}
              autoComplete="off"
              placeholder="编号、类型或聚类名"
              onChange={(event) => changeSearch(event.target.value)}
            />
            <label className={styles.clusterLabel} htmlFor="memory-cluster">聚类</label>
            <select
              id="memory-cluster"
              className={styles.clusterSelect}
              value={clusterFilter}
              onChange={(event) => changeCluster(event.target.value)}
            >
              <option value="all">全部聚类</option>
              {clusterOptions.map((option) => (
                <option key={option.key} value={option.key}>{option.label}</option>
              ))}
            </select>
          </div>
        </div>

        {filteredPoints.length === 0 ? (
          <EmptyPanel
            title={points.length === 0 ? "暂无可展示的记忆抽样" : "没有匹配的记忆"}
            description={points.length === 0
              ? "当前索引没有可浏览的点，请稍后刷新。"
              : "试试其他类型、聚类或搜索词。"}
          >
            {points.length === 0 ? (
              <Button variant="secondary" onClick={refreshIndex} disabled={nebula.isFetching}>刷新索引</Button>
            ) : (
              <Button variant="secondary" onClick={clearFilters}>清除筛选</Button>
            )}
          </EmptyPanel>
        ) : (
          <>
            <ol className={styles.pointList} aria-label="记忆抽样点">
              {visiblePoints.map((point) => {
                const meta = TIER_META[point[3]];
                const id = pointId(point);
                const label = clusterLabel(data.clusters, point[3], point[4]);
                const ordinal = timelineOrdinals.get(pointKey(point));
                const accessibleName = ordinal
                  ? `查看${meta.label} ${label} 第 ${ordinal} 点`
                  : `查看${meta.label} ${id}`;
                return (
                  <li key={pointKey(point)}>
                    <button
                      type="button"
                      className={styles.pointButton}
                      aria-label={accessibleName}
                      onClick={() => setSelected(point)}
                    >
                      <span className={styles.tierCode}>{meta.code}</span>
                      <span className={styles.pointCopy}>
                        <span className={styles.pointTitle}>
                          {label}
                        </span>
                        <span className={styles.pointMeta}>
                          {meta.label} ·{" "}
                          <span className="mono">
                            {ordinal ? `${id} · 第 ${ordinal} 点` : id}
                          </span>
                        </span>
                      </span>
                      <span className={styles.arrow} aria-hidden="true">→</span>
                    </button>
                  </li>
                );
              })}
            </ol>
            {canLoadMore ? (
              <div className={styles.loadMore}>
                <Button variant="secondary" onClick={() => setVisibleCount((count) => count + PAGE_SIZE)}>
                  加载更多（剩余 {formatNumber(filteredPoints.length - visiblePoints.length)}）
                </Button>
              </div>
            ) : (
              <p className={styles.end}>已显示全部 {formatNumber(filteredPoints.length)} 条抽样记录</p>
            )}
          </>
        )}
      </section>

      <MemoryDetailDrawer
        key={selected ? pointKey(selected) : "closed"}
        point={selected}
        onClose={() => setSelected(null)}
      />
    </div>
  );
}
