import styles from "./Spinner.module.css";

export function Spinner({ label = "加载中" }: { label?: string }) {
  return (
    <span className={styles.spinner} role="status" aria-label={label}>
      <span aria-hidden="true" />
    </span>
  );
}
