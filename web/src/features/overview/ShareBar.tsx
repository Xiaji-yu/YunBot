import { type JSX } from "react";
import styles from "./OverviewPage.module.css";

export interface ShareBarItem {
  label: string;
  value: number;
}

/** 最大项用强调色，其余依次降档；超出灰阶档数后停在最后一档。 */
const SHARE_COLORS = [
  "var(--accent)",
  "var(--ink-soft)",
  "var(--line)",
  "var(--line-soft)",
];

function sharePercent(value: number, total: number) {
  return total > 0 ? (value / total) * 100 : 0;
}

/**
 * 收入构成堆叠条：高 8px 的水平分段条，宽度按各项占比分配。
 * 分母是 items 各项之和；items 为空或全 0 时不渲染（返回 null）。
 * 每段带 title（如「primary-engine 66.7%」），整条用 aria-label 说明它是什么。
 */
export function ShareBar({
  items,
  ariaLabel,
}: {
  items: ShareBarItem[];
  ariaLabel: string;
}): JSX.Element | null {
  const values = items.map((item) => (
    Number.isFinite(item.value) && item.value > 0 ? item.value : 0
  ));
  const total = values.reduce((sum, value) => sum + value, 0);
  if (!items.length || total <= 0) return null;

  // 配色按值排名（并列保持输入顺序），渲染顺序仍是输入顺序。
  const order = items
    .map((_, index) => index)
    .sort((left, right) => values[right] - values[left] || left - right);
  const ranks = items.map((_, index) => order.indexOf(index));

  return (
    <div className={styles.shareBar} role="img" aria-label={ariaLabel}>
      {items.map((item, index) => {
        const percent = sharePercent(values[index], total);
        return (
          <span
            key={`${item.label}-${index}`}
            style={{
              width: `${percent}%`,
              background: SHARE_COLORS[Math.min(ranks[index], SHARE_COLORS.length - 1)],
            }}
            title={`${item.label} ${percent.toFixed(1)}%`}
          />
        );
      })}
    </div>
  );
}
