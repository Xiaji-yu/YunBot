import { useEffect, useState, type FormEvent } from "react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { Spinner } from "../../components/Spinner";
import { Tooltip } from "../../components/Tooltip";
import { loginErrorMessage } from "../../lib/api/client";
import { clearPrefilledToken, takePrefilledToken } from "../../lib/session";
import { useAuth } from "./AuthProvider";
import styles from "./LoginPage.module.css";

export function LoginPage() {
  const { session, login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [token, setToken] = useState(takePrefilledToken);
  const [totpCode, setTotpCode] = useState("");
  const [totpRequired, setTotpRequired] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    clearPrefilledToken();
  }, []);

  if (session) return <Navigate to="/overview" replace />;

  const from = (location.state as { from?: string } | null)?.from ?? "/overview";

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await login(token, totpCode);
      setToken("");
      setTotpCode("");
      navigate(from, { replace: true });
    } catch (cause) {
      if (cause instanceof Error && cause.message.includes("totp_required")) {
        setTotpRequired(true);
      }
      setError(loginErrorMessage(cause));
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className={styles.page}>
      <section className={styles.intro} aria-labelledby="beta-title">
        <div className={styles.introTop}>
          <span className="mono">YUNBOT / CONTROL PLANE</span>
          <span className={styles.betaBadge}>新版 beta</span>
        </div>
        <div className={styles.introBody}>
          <p className={styles.kicker}>运行状态 · 配置 · 自动化 · 数据维护</p>
          <h1 id="beta-title">把机器人管理，<br />放回一张工程图纸。</h1>
          <p className={styles.lede}>
            新版控制台采用清晰的侧边导航、工程图式信息层级与稳定的数据交互。
            当前与旧版并行运行，不会替换现有入口。
          </p>
        </div>
        <dl className={styles.specs}>
          <div><dt>入口</dt><dd>/agent-beta</dd></div>
          <div><dt>旧版</dt><dd>保持可用</dd></div>
          <div><dt>阶段</dt><dd>P1 / 基础骨架</dd></div>
        </dl>
      </section>

      <section className={styles.formPanel} aria-labelledby="login-title">
        <div className={styles.formWrap}>
          <div className={styles.formHeading}>
            <span className="mono">SECURE SESSION</span>
            <h2 id="login-title">登录 YunBot 控制台</h2>
            <p>使用 web token 换取当前标签页的会话凭证。</p>
          </div>

          {error ? <Alert tone="danger" title="登录未完成">{error}</Alert> : null}

          <form onSubmit={onSubmit} className={styles.form}>
            <div className={styles.field}>
              <label htmlFor="login-token">访问 token</label>
              <input
                id="login-token"
                type="password"
                name="token"
                autoComplete="current-password"
                spellCheck={false}
                required
                value={token}
                onChange={(event) => setToken(event.target.value)}
              />
              <small>原始 token 仅用于登录，不会写入浏览器存储。</small>
            </div>

            <div className={styles.field}>
              <div className={styles.labelRow}>
                <label htmlFor="login-totp">2FA 验证码</label>
                <Tooltip label="启用写入面时必填。私聊 bot 发送 /2fa 可获取 6 位滚动码。">
                  <button type="button" className={styles.help} aria-label="2FA 帮助">?</button>
                </Tooltip>
                <em>{totpRequired ? "必填" : "如启用"}</em>
              </div>
              <input
                id="login-totp"
                type="text"
                name="totp"
                inputMode="numeric"
                autoComplete="one-time-code"
                pattern="[0-9]*"
                maxLength={6}
                aria-required={totpRequired}
                value={totpCode}
                onChange={(event) => setTotpCode(event.target.value.replace(/\D/g, ""))}
              />
            </div>

            <Button type="submit" variant="primary" disabled={busy || !token}>
              {busy ? <Spinner label="正在登录" /> : null}
              {busy ? "正在验证…" : "登录控制台"}
            </Button>
          </form>

          <div className={styles.footer}>
            <a href="/agent-web/">← 返回旧版</a>
            <span>会话仅保存在 sessionStorage</span>
          </div>
        </div>
      </section>
    </main>
  );
}
