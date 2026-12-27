import { useEffect, useState, type FormEvent } from "react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { Spinner } from "../../components/Spinner";
import { Tooltip } from "../../components/Tooltip";
import { loginErrorMessage } from "../../lib/api/client";
import { clearPrefilledToken, takePrefilledToken } from "../../lib/session";
import { useAuth } from "./AuthProvider";
import { LoginAuthOverlay } from "./LoginAuthOverlay";
import styles from "./LoginPage.module.css";

const MIN_AUTH_MS = 1300;
const COMPLETE_HOLD_MS = 280;

function safeReturnPath(state: unknown): string {
  const raw = (state as { from?: unknown } | null)?.from;
  if (typeof raw !== "string") return "/overview";
  if (!raw.startsWith("/") || raw.startsWith("//") || raw.includes("\\")) {
    return "/overview";
  }
  for (let index = 0; index < raw.length; index += 1) {
    if (raw.charCodeAt(index) <= 0x1f) return "/overview";
  }
  if (raw === "/login" || raw.startsWith("/login?")) return "/overview";
  return raw;
}

function delay(ms: number) {
  return new Promise<void>((resolve) => {
    window.setTimeout(resolve, ms);
  });
}

export function LoginPage() {
  const { session, login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [token, setToken] = useState(takePrefilledToken);
  const [totpCode, setTotpCode] = useState("");
  const [totpRequired, setTotpRequired] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [authProgress, setAuthProgress] = useState(0);
  const [authComplete, setAuthComplete] = useState(false);

  useEffect(() => {
    document.title = "登录 · YunBot 控制台";
    clearPrefilledToken();
  }, []);

  useEffect(() => {
    if (!busy) return;
    const startedAt = performance.now();
    const timer = window.setInterval(() => {
      const elapsed = performance.now() - startedAt;
      const next = Math.min(92, Math.round((elapsed / MIN_AUTH_MS) * 92));
      setAuthProgress((previous) => Math.max(previous, next));
    }, 50);
    return () => window.clearInterval(timer);
  }, [busy]);

  const from = safeReturnPath(location.state);

  if (session && !busy) return <Navigate to={from} replace />;

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError("");
    setAuthProgress(0);
    setAuthComplete(false);
    try {
      await Promise.all([login(token, totpCode), delay(MIN_AUTH_MS)]);
      setAuthProgress(100);
      setAuthComplete(true);
      await delay(COMPLETE_HOLD_MS);
      setToken("");
      setTotpCode("");
      clearPrefilledToken();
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
    <main className={styles.page} aria-busy={busy}>
      {busy ? <LoginAuthOverlay progress={authProgress} complete={authComplete} /> : null}
      <section className={styles.intro} aria-labelledby="beta-title">
        <div className={styles.introTop}>
          <strong>YunBot</strong>
          <span className={styles.betaBadge}>新版 beta</span>
        </div>
        <div className={styles.introBody}>
          <svg className={styles.robot} viewBox="0 0 360 212" fill="none" stroke="currentColor" aria-hidden="true">
            <circle cx="180" cy="106" r="102" strokeDasharray="2 6" />
            <ellipse cx="180" cy="106" rx="155" ry="62" transform="rotate(-16 180 106)" />
            <path d="M12 106h336M180 0v212" strokeDasharray="4 6" />
            <g strokeWidth="4" strokeLinecap="round" strokeLinejoin="round" stroke="#a1f6cc" fill="#103e36">
              <path d="M180 48v26M113 104v18m134-18v18" />
              <circle cx="180" cy="44" r="6" />
              <rect x="124" y="73" width="112" height="80" rx="26" />
              <path d="M159 103v12m42-12v12m-29 15q8 6 16 0" strokeWidth="7" />
            </g>
            <path d="M64 57v18m-9-9h18m210 79v26m-13-13h26" stroke="#a1f6cc" strokeWidth="2" />
          </svg>
          <h1 id="beta-title">机器人管理中心</h1>
          <p className={styles.lede}>查看运行状态，管理模型配置与自动化任务。</p>
        </div>
        <span className="mono">YUNBOT / CONTROL PLANE · <span className={styles.entry}>/agent-beta</span></span>
      </section>

      <section className={styles.formPanel} aria-labelledby="login-title">
        <div className={styles.formWrap}>
          <div className={styles.formHeading}>
            <h2 id="login-title">登录 YunBot 控制台</h2>
            <p>使用 Web 访问令牌登录，当前会话仅在本标签页有效。</p>
          </div>

          {error ? <Alert tone="danger" title="登录未完成">{error}</Alert> : null}

          <form onSubmit={onSubmit} className={styles.form}>
            <div className={styles.field}>
              <label htmlFor="login-token">访问 token</label>
              <input
                id="login-token"
                type="password"
                name="token"
                placeholder="输入访问 token"
                autoComplete="current-password"
                spellCheck={false}
                required
                disabled={busy}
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
                placeholder="6 位数字"
                inputMode="numeric"
                autoComplete="one-time-code"
                pattern="[0-9]*"
                maxLength={6}
                aria-required={totpRequired}
                disabled={busy}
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
            <span>关闭标签页后会话清除</span>
          </div>
        </div>
      </section>
    </main>
  );
}
