import { useState, type JSX } from "react";
import type { UsagePoint } from "../../lib/api/types";
import styles from "./OverviewPage.module.css";

/** viewBox 坐标系：横向 1000、纵向 100；配合 preserveAspectRatio="none" 铺满 .chartWrap。 */
const WIDTH = 1000;
const HEIGHT = 100;
/** 上下留白（viewBox 单位），避免线宽被边缘裁掉。 */
const TOP = 6;
const BOTTOM = 4;
/** 左右各留 2% 宽度，首末点不贴边。 */
const INSET_X = 0.02;
/** 水平虚线网格条数。 */
const GRID_LINES = 4;

const numberFormatter = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 0 });

function formatCount(value: number) {
  return typeof value === "number" && Number.isFinite(value) ? numberFormatter.format(value) : "—";
}

/** 第 index 个点在横向上的位置（0–1 的比例）。 */
function xFraction(index: number, count: number) {
  if (count < 2) return 0.5;
  return INSET_X + (index / (count - 1)) * (1 - INSET_X * 2);
}

function yFor(value: number, max: number) {
  const plot = HEIGHT - TOP - BOTTOM;
  const ratio = Number.isFinite(value) ? Math.min(1, Math.max(0, value / max)) : 0;
  return HEIGHT - BOTTOM - ratio * plot;
}

function polylinePoints(values: number[], max: number) {
  return values
    .map((value, index) => {
      const x = (xFraction(index, values.length) * WIDTH).toFixed(2);
      return `${x},${yFor(value, max).toFixed(2)}`;
    })
    .join(" ");
}

/**
 * 趋势图：Prompt / Completion 双序列折线。
 * 整块 aria-hidden（装饰），明细由下方每日表承担；提示框支持鼠标悬停与触屏点按。
 */
export function TrendChart({ points }: { points: UsagePoint[] }): JSX.Element {
  const [activeIndex, setActiveIndex] = useState<number | null>(null);
  const count = points.length;
  const max = Math.max(
    1,
    ...points.map((point) => point.prompt),
    ...points.map((point) => point.completion),
  );
  // 数据变短时丢弃越界的选中项，避免越界读取。
  const active = activeIndex !== null && activeIndex < count ? activeIndex : null;
  const activePoint = active === null ? null : points[active];
  const step = count > 1 ? (1 - INSET_X * 2) / (count - 1) : 1;
  const gridYs = Array.from(
    { length: GRID_LINES },
    (_, index) => TOP + (index / (GRID_LINES - 1)) * (HEIGHT - TOP - BOTTOM),
  );
  const activeCenter = active === null ? 0.5 : xFraction(active, count);
  // 提示框靠边时贴左/贴右，避免伸出 .chartWrap 撑出横向滚动条。
  const align = activeCenter < 0.3 ? "flex-start" : activeCenter > 0.7 ? "flex-end" : "center";

  return (
    <div className={styles.chartWrap} aria-hidden="true">
      <svg
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        width="100%"
        height="100%"
        preserveAspectRatio="none"
        focusable="false"
      >
        <g className={styles.chartGrid}>
          {gridYs.map((y) => (
            <line
              key={y}
              x1={0}
              x2={WIDTH}
              y1={y}
              y2={y}
              stroke="var(--line-soft)"
              strokeWidth={1}
              strokeDasharray="4 4"
              vectorEffect="non-scaling-stroke"
            />
          ))}
        </g>
        {count ? (
          <>
            <polyline
              data-series="prompt"
              points={polylinePoints(points.map((point) => point.prompt), max)}
              fill="none"
              stroke="var(--ink)"
              strokeWidth={2}
              strokeLinecap="round"
              strokeLinejoin="round"
              vectorEffect="non-scaling-stroke"
            />
            <polyline
              data-series="completion"
              points={polylinePoints(points.map((point) => point.completion), max)}
              fill="none"
              stroke="var(--accent)"
              strokeWidth={2}
              strokeLinecap="round"
              strokeLinejoin="round"
              vectorEffect="non-scaling-stroke"
            />
          </>
        ) : null}
      </svg>

      {points.map((point, index) => {
        const center = xFraction(index, count);
        const left = count > 1 ? Math.max(0, center - step / 2) : 0;
        const right = count > 1 ? Math.min(1, center + step / 2) : 1;
        return (
          <div
            key={`${point.date}-${index}`}
            className={styles.chartHit}
            data-hit={index}
            style={{
              left: `${(left * 100).toFixed(4)}%`,
              width: `${((right - left) * 100).toFixed(4)}%`,
            }}
            onMouseEnter={() => setActiveIndex(index)}
            onPointerDown={() => setActiveIndex(index)}
            onTouchStart={() => setActiveIndex(index)}
            onMouseLeave={() => setActiveIndex(null)}
            onPointerLeave={(event) => {
              // 触屏手指抬起时触点消失，不是「移开」：保留提示框，鼠标移开照常清空。
              if (event.pointerType !== "touch") setActiveIndex(null);
            }}
          />
        );
      })}

      {activePoint ? (
        <>
          <div
            className={styles.chartGuide}
            style={{ left: `${(activeCenter * 100).toFixed(4)}%` }}
          />
          <p
            className={styles.chartTooltip}
            data-testid="trend-tooltip"
            style={{ justifyContent: align }}
          >
            <span>
              {`${activePoint.date || "—"} · Prompt ${formatCount(activePoint.prompt)} · Completion ${formatCount(activePoint.completion)} · 合计 ${formatCount(activePoint.total)}`}
            </span>
          </p>
        </>
      ) : null}
    </div>
  );
}
