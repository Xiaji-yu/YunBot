import { Component, type ErrorInfo, type ReactNode } from "react";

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
      <main className="error-page">
        <span className="mono">BETA / RENDER ERROR</span>
        <h1>页面暂时无法显示</h1>
        <p>前端发生了未预期错误。你的配置与数据没有被修改。</p>
        <div className="error-actions">
          <button type="button" onClick={() => window.location.reload()}>
            重新加载
          </button>
          <a href="/agent-web/">返回旧版</a>
        </div>
      </main>
    );
  }
}
