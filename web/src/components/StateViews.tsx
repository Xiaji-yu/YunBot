import type { ReactNode } from "react";
import { Alert } from "./Alert";
import { Button } from "./Button";
import { Spinner } from "./Spinner";
import styles from "./StateViews.module.css";

export function LoadingPanel({ label = "正在读取数据" }: { label?: string }) {
  return (
    <div className={styles.panel} role="status" data-page-loading="true">
      <Spinner label={label} />
      <span>{label}…</span>
    </div>
  );
}

export function ErrorPanel({
  title = "数据读取失败",
  message,
  onRetry,
}: {
  title?: string;
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div className={styles.panel}>
      <Alert tone="danger" title={title}>{message}</Alert>
      {onRetry ? (
        <Button type="button" variant="secondary" onClick={onRetry}>
          重新读取
        </Button>
      ) : null}
    </div>
  );
}

export function EmptyPanel({
  title,
  description,
  message,
  children,
}: {
  title?: string;
  description?: string;
  message?: string;
  children?: ReactNode;
}) {
  return (
    <div className={styles.empty}>
      {title ? <strong>{title}</strong> : null}
      {description || message ? <p>{description || message}</p> : null}
      {children ?? null}
    </div>
  );
}
