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

      <Alert tone="info" title="当前路径没有对应的 beta 页面">
        请检查地址是否正确，或从左侧导航返回已有页面。旧版
        <a href="/agent-web/"> /agent-web/ </a>
        保持完整可用；新版不会自动改变或重定向未知入口。
      </Alert>

      <section className={styles.blueprint} aria-label="可用的返回入口">
        <div className={styles.cell}>
          <span>当前路径</span>
          <strong>未匹配</strong>
          <p>该地址尚未接入 beta 控制台页面。</p>
        </div>
        <div className={styles.cell}>
          <span>工作台</span>
          <a href="/agent-beta/overview">前往运行总览</a>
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
