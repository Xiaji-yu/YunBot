import { useContext, useEffect, useId, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { acquireDialogLock, DialogStackContext } from "./dialogLock";
import styles from "./Drawer.module.css";

const keepOpen = () => undefined;

export function Drawer({
  open,
  title,
  eyebrow = "NAVIGATION",
  closeLabel = "关闭导航",
  size = "regular",
  side = "right",
  busy = false,
  onClose,
  children,
}: {
  open: boolean;
  title: string;
  eyebrow?: string;
  closeLabel?: string;
  size?: "regular" | "wide";
  side?: "left" | "right";
  busy?: boolean;
  onClose: () => void;
  children: ReactNode;
}) {
  const titleId = useId();
  const parentDialogId = useContext(DialogStackContext);
  const layer = useRef<HTMLDivElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  const onCloseRef = useRef(onClose);

  useEffect(() => {
    onCloseRef.current = busy ? keepOpen : onClose;
  }, [busy, onClose]);

  useEffect(() => {
    if (!open || !layer.current || !panel.current) return;
    return acquireDialogLock({
      id: titleId,
      parentId: parentDialogId,
      layer: layer.current,
      panel: panel.current,
      onClose: () => onCloseRef.current(),
      initialFocus: closeButton.current,
    });
  }, [open, parentDialogId, titleId]);

  if (!open) return null;

  return createPortal(
    <DialogStackContext.Provider value={titleId}>
      <div ref={layer} className={`${styles.layer} ${side === "left" ? styles.left : ""}`}>
        <div
          className={`${styles.backdrop} ${busy ? styles.backdropBusy : ""}`}
          aria-hidden="true"
          data-drawer-backdrop="true"
          data-busy={busy ? "true" : undefined}
          onClick={busy ? undefined : () => onCloseRef.current()}
        />
        <div
          ref={panel}
          className={`${styles.panel} ${size === "wide" ? styles.wide : ""}`}
          role="dialog"
          aria-modal="true"
          aria-labelledby={titleId}
          tabIndex={-1}
        >
          <header className={styles.header}>
            <div>
              <span className="mono">{eyebrow}</span>
              <h2 id={titleId}>{title}</h2>
            </div>
            <button
              ref={closeButton}
              type="button"
              className={styles.close}
              aria-label={closeLabel}
              onClick={busy ? undefined : onClose}
              disabled={busy}
            >
              ×
            </button>
          </header>
          <div className={styles.body}>{children}</div>
        </div>
      </div>
    </DialogStackContext.Provider>,
    document.body,
  );
}
