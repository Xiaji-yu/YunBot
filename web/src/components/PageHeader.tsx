import type { ReactNode } from "react";
import styles from "./PageHeader.module.css";

export function PageHeader({
  code,
  title,
  description,
  actions,
}: {
  code: string;
  title: string;
  description: string;
  actions?: ReactNode;
}) {
  return (
    <header className={styles.header}>
      <div className={styles.copy}>
        <span className="visually-hidden">BETA / {code}</span>
        <div className={styles.draftRef} data-cad="true" aria-hidden="true">
          <span>DWG {code}</span>
          <span>SCALE 1:1</span>
          <span>REV A</span>
        </div>
        <h1>{title}</h1>
        <p>{description}</p>
      </div>
      {actions ? <div className={styles.actions}>{actions}</div> : null}
    </header>
  );
}
