import { THEME_LABELS, useTheme, type ThemeId } from "../lib/theme";
import styles from "./ThemeToggle.module.css";

const OPTIONS: ThemeId[] = ["blueprint", "classic"];

export function ThemeToggle({ className }: { className?: string }) {
  const { theme, setTheme } = useTheme();

  return (
    <div
      className={[styles.root, className].filter(Boolean).join(" ")}
      role="group"
      aria-label="界面主题"
    >
      <span className={styles.label} aria-hidden="true">
        主题
      </span>
      <div className={styles.segmented}>
        {OPTIONS.map((option) => (
          <button
            key={option}
            type="button"
            className={`${styles.option} ${theme === option ? styles.active : ""}`}
            aria-pressed={theme === option}
            title={option === "blueprint" ? "工程图纸 · 暖纸墨绿" : "经典墨绿 · 配色备案"}
            onClick={() => setTheme(option)}
          >
            {THEME_LABELS[option]}
          </button>
        ))}
      </div>
    </div>
  );
}
