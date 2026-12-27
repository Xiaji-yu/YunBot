import { Link } from "react-router-dom";
import styles from "./ConfigLinks.module.css";

export interface ConfigLink {
  to: string;
  label: string;
}

export function ConfigLinks({ links }: { links: ConfigLink[] }) {
  return (
    <nav className={styles.links} aria-label="相关配置明细">
      <span className={styles.label}>原始配置项</span>
      {links.map((link) => (
        <Link key={link.to} to={link.to} className={styles.link}>
          {link.label}
        </Link>
      ))}
    </nav>
  );
}
