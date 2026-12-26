import type { ReactNode } from "react";
import { Alert } from "./Alert";
import { Button } from "./Button";
import { Modal } from "./Modal";
import { Spinner } from "./Spinner";
import styles from "./ConfirmDialog.module.css";

export function ConfirmDialog({
  open,
  title,
  summary,
  confirmLabel = "确认修改",
  tone = "primary",
  busy = false,
  confirmDisabled = false,
  error = "",
  warning = "",
  onCancel,
  onConfirm,
  children,
}: {
  open: boolean;
  title: string;
  summary: string;
  confirmLabel?: string;
  tone?: "primary" | "danger";
  busy?: boolean;
  confirmDisabled?: boolean;
  error?: string;
  warning?: string;
  onCancel: () => void;
  onConfirm: () => void;
  children?: ReactNode;
}) {
  return (
    <Modal
      open={open}
      title={title}
      eyebrow="REVIEW / CONFIRM"
      closeLabel="取消并关闭"
      busy={busy}
      onClose={onCancel}
    >
      <div className={styles.content}>
        <p className={styles.summary}>{summary}</p>
        {warning ? <Alert tone="warning" title="影响提示">{warning}</Alert> : null}
        {error ? <Alert tone="danger" title="操作未完成">{error}</Alert> : null}
        {children}
        <div className={styles.actions}>
          <Button type="button" variant="ghost" onClick={onCancel} disabled={busy}>
            取消
          </Button>
          <Button
            type="button"
            variant={tone === "danger" ? "danger" : "primary"}
            onClick={onConfirm}
            disabled={busy || confirmDisabled}
          >
            {busy ? <Spinner label="正在执行" /> : null}
            {busy ? "正在执行…" : confirmLabel}
          </Button>
        </div>
      </div>
    </Modal>
  );
}
