import { Component, type ErrorInfo, type ReactNode } from "react";
import styles from "./ErrorBoundary.module.css";

export class ErrorBoundary extends Component<
  { children: ReactNode },
  { failed: boolean }
> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("beta web render failed", error, info.componentStack);
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <main className={styles.page}>
        <span className="mono">BETA / RENDER ERROR</span>
        <h1>页面暂时无法显示</h1>
        <p>
          前端发生了未预期错误。请重新加载页面，并核对刚才的写操作是否已在服务端生效；如有疑问可先返回旧版查看。
        </p>
        <div className={styles.actions}>
          <button type="button" onClick={() => window.location.reload()}>
            重新加载
          </button>
          <a href="/agent-web/">返回旧版</a>
        </div>
      </main>
    );
  }
}
