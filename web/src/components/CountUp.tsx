import { useEffect, useRef, useState, type JSX } from "react";

const DURATION_MS = 300;
const REDUCED_MOTION_QUERY = "(prefers-reduced-motion: reduce)";

type Run = {
  started: boolean;
  target: number;
  frame: number | null;
  observer: IntersectionObserver | null;
};

export function CountUp({
  value,
  format,
}: {
  value: number;
  format: (value: number) => string;
}): JSX.Element {
  // 只保存递增过程中的中间值；null 表示直接渲染终值（首帧即终值）。
  const [progress, setProgress] = useState<{ target: number; current: number } | null>(null);
  const nodeRef = useRef<HTMLSpanElement>(null);
  const latestRef = useRef(value);

  useEffect(() => {
    latestRef.current = value;
  }, [value]);

  useEffect(() => {
    const node = nodeRef.current;
    if (!node) return;
    // 无 IO / 无 rAF / 减少动态效果：保持终值，不做任何递增。
    if (typeof IntersectionObserver !== "function" || typeof requestAnimationFrame !== "function") return;
    if (window.matchMedia?.(REDUCED_MOTION_QUERY).matches) return;

    const run: Run = { started: false, target: latestRef.current, frame: null, observer: null };
    let start: number | null = null;

    const finish = () => {
      run.frame = null;
      setProgress(null);
      run.observer?.disconnect();
      run.observer = null;
    };

    const step = (now: number) => {
      if (start === null) start = now;
      // 数据更新只替换文本：目标变了就收尾，不重播。
      if (latestRef.current !== run.target) {
        finish();
        return;
      }
      const t = Math.min(1, (now - start) / DURATION_MS);
      if (t >= 1) {
        finish();
        return;
      }
      const p = 1 - (1 - t) ** 3;
      setProgress({ target: run.target, current: Math.round(run.target * p) });
      run.frame = requestAnimationFrame(step);
    };

    run.observer = new IntersectionObserver((entries) => {
      if (run.started || !entries.some((entry) => entry.isIntersecting)) return;
      run.started = true;
      run.target = latestRef.current;
      run.frame = requestAnimationFrame(step);
    });
    run.observer.observe(node);

    return () => {
      if (run.frame !== null) cancelAnimationFrame(run.frame);
      run.frame = null;
      run.observer?.disconnect();
      run.observer = null;
    };
  }, []);

  // 渲染期派生：value 变化（或从未播放）时直接显示终值。
  const current = progress && progress.target === value ? progress.current : value;

  return (
    <span data-count-up="true" ref={nodeRef}>
      {format(current)}
    </span>
  );
}
