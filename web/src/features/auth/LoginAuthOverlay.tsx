import styles from "./LoginAuthOverlay.module.css";

export const AUTH_STEPS = [
  "正在验证秘钥",
  "校验双因素验证码",
  "申请会话凭证",
  "建立安全会话",
] as const;

const TOTAL_CELLS = 22;

export function authStepForProgress(progress: number): number {
  if (progress < 24) return 0;
  if (progress < 50) return 1;
  if (progress < 76) return 2;
  return 3;
}

export function LoginAuthOverlay({
  progress,
  complete,
}: {
  progress: number;
  complete: boolean;
}) {
  const clamped = Math.max(0, Math.min(100, Math.round(progress)));
  const stepIndex = authStepForProgress(clamped);
  const filled = Math.round((clamped / 100) * TOTAL_CELLS);
  const bar = `${"█".repeat(filled)}${"░".repeat(TOTAL_CELLS - filled)}`;
  const activeLabel = complete ? "安全会话已建立" : AUTH_STEPS[stepIndex];

  return (
    <div className={styles.layer}>
      <div
        className={styles.terminal}
        role="status"
        aria-live="polite"
        aria-label="登录验证"
      >
        <div className={styles.titleBar} aria-hidden="true">
          <span>C:\YUNBOT\AUTH.EXE</span>
          <span className={styles.titleMeta}>SECURE GATE</span>
        </div>

        <div className={styles.screen}>
          <div className={styles.banner} aria-hidden="true">
            <span>YUNBOT SECURITY GATE</span>
            <span>v2.6</span>
          </div>

          <ol className={styles.steps}>
            {AUTH_STEPS.map((label, index) => {
              const done = complete || index < stepIndex;
              const active = !complete && index === stepIndex;
              const state = done ? "done" : active ? "active" : "pending";
              return (
                <li key={label} className={styles[state]}>
                  <span className={styles.prompt} aria-hidden="true">&gt;</span>
                  <span className={styles.stepLabel}>{label}</span>
                  <span className={styles.dots} aria-hidden="true" />
                  <span className={styles.stepState}>
                    {complete ? "[ OK ]" : done || active ? "[ .. ]" : "[    ]"}
                  </span>
                </li>
              );
            })}
          </ol>

          <p className={styles.activeStep}>
            {activeLabel}
            <span className={styles.cursor} aria-hidden="true">█</span>
          </p>

          <div
            className={styles.progressRow}
            role="progressbar"
            aria-label="登录验证进度"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={clamped}
            aria-valuetext={`${clamped}% · ${activeLabel}`}
          >
            <span className={styles.bracket} aria-hidden="true">[</span>
            <span className={styles.bar} aria-hidden="true">{bar}</span>
            <span className={styles.bracket} aria-hidden="true">]</span>
            <span className={styles.percent}>{String(clamped).padStart(3, " ")}%</span>
          </div>

          <div className={styles.foot} aria-hidden="true">
            <span>SESSION: {complete ? "READY" : "PENDING"}</span>
            <span>TOKEN: NOT STORED</span>
          </div>
        </div>
      </div>
    </div>
  );
}
