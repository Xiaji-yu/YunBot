import { useLocation } from "react-router-dom";
import { Alert } from "../components/Alert";
import { PAGE_META } from "./navigation";
import styles from "./PlaceholderPage.module.css";

export function PlaceholderPage() {
  const { pathname } = useLocation();
  const meta = PAGE_META.get(pathname);

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <div>
          <span className="mono">BETA / {meta?.code ?? "00"}</span>
          <h1>{meta?.title ?? "控制台"}</h1>
          <p>{meta?.description ?? "新版控制台"}</p>
        </div>
        <code>{pathname}</code>
      </header>

      <Alert tone="info" title="基础骨架已就绪，业务页面尚未迁移">
        当前批次只完成 beta 路由、登录、导航与通用交互组件。旧版
        <a href="/agent-web/"> /agent-web/ </a>
        保持完整可用；本页数据将在后续批次接入现有 API。
      </Alert>

      <section className={styles.blueprint} aria-label="当前实施状态">
        <div className={styles.cell}>
          <span>当前阶段</span>
          <strong>P1 / SHELL</strong>
          <p>路由、登录、侧边栏与移动导航</p>
        </div>
        <div className={styles.cell}>
          <span>数据接入</span>
          <strong>P2 / P3</strong>
          <p>沿用 36 个现有 API，不改变安全契约</p>
        </div>
        <div className={styles.cell}>
          <span>旧版入口</span>
          <strong>ONLINE</strong>
          <p>双线并行，不自动跳转</p>
        </div>
      </section>
    </div>
  );
}
