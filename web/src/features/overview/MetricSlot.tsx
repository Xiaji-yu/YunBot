import { type JSX } from "react";

/** 插槽固定高度（px），与 `.metricSlot { height: 32px }` 保持一致。 */
const SLOT_HEIGHT = 32;
/** 每个数据点占用的横向步长（viewBox 单位）：7 个点 ≈ 168×32，接近插槽的宽高比。 */
const STEP = 24;
/** 上下留白，避免线宽与柱底被 viewBox 边缘裁掉。 */
const INSET = 2;
/** 细柱宽度（viewBox 单位），必须小于 STEP 才能留出柱间空隙。 */
const BAR_WIDTH = 8;

function slotWidth(count: number) {
  return Math.max(count, 1) * STEP;
}

function slotSvgProps(count: number) {
  return {
    "aria-hidden": true,
    viewBox: `0 0 ${slotWidth(count)} ${SLOT_HEIGHT}`,
    width: "100%",
    height: SLOT_HEIGHT,
    // 等比自适应（默认 meet），不用 "none" 拉伸：任何视口都不会撑出横向滚动条。
    preserveAspectRatio: "xMidYMid meet",
  } as const;
}

/** 指标卡插槽：近 N 天折线（强调色、线宽 1.5、无填充）。 */
export function MetricSparkline({ values }: { values: number[] }): JSX.Element {
  const drawable = values.length >= 2;
  const max = Math.max(1, ...values);
  const stepX = drawable ? (slotWidth(values.length) - INSET * 2) / (values.length - 1) : 0;
  const points = drawable
    ? values
      .map((value, index) => {
        const x = INSET + index * stepX;
        const y = SLOT_HEIGHT - INSET - (value / max) * (SLOT_HEIGHT - INSET * 2);
        return `${x.toFixed(2)},${y.toFixed(2)}`;
      })
      .join(" ")
    : "";

  return (
    <svg {...slotSvgProps(values.length)}>
      {drawable ? (
        <polyline
          points={points}
          fill="none"
          stroke="var(--accent)"
          strokeWidth={1.5}
          strokeLinecap="round"
          strokeLinejoin="round"
          vectorEffect="non-scaling-stroke"
        />
      ) : null}
    </svg>
  );
}

/** 指标卡插槽：近 N 天细柱（灰阶为主，最新一根用强调色）。 */
export function MetricBars({ values }: { values: number[] }): JSX.Element {
  const drawable = values.length >= 2;
  const max = Math.max(1, ...values);

  return (
    <svg {...slotSvgProps(values.length)}>
      {drawable
        ? values.map((value, index) => {
          const height = Math.max(1, (value / max) * (SLOT_HEIGHT - INSET));
          const latest = index === values.length - 1;
          return (
            <rect
              key={index}
              x={index * STEP + (STEP - BAR_WIDTH) / 2}
              y={SLOT_HEIGHT - height}
              width={BAR_WIDTH}
              height={height}
              rx={1}
              fill={latest ? "var(--accent)" : "var(--line)"}
            />
          );
        })
        : null}
    </svg>
  );
}
