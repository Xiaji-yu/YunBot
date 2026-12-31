import { useEffect, useState, type FormEvent } from "react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { Spinner } from "../../components/Spinner";
import { ThemeToggle } from "../../components/ThemeToggle";
import { Tooltip } from "../../components/Tooltip";
import { loginErrorMessage } from "../../lib/api/client";
import { clearPrefilledToken, takePrefilledToken } from "../../lib/session";
import { useTheme } from "../../lib/theme";
import { useAuth } from "./AuthProvider";
import { LoginAuthOverlay } from "./LoginAuthOverlay";
import styles from "./LoginPage.module.css";

const MIN_AUTH_MS = 1300;
const COMPLETE_HOLD_MS = 280;

const INTRO_COPY = {
  blueprint: {
    title: "把机器人管理，画进一张工程图纸。",
    description:
      "新版控制台用侧边索引、工程网格与稳定的数据交互，把运行状态、模型配置和自动化任务收进同一张图纸。旧版继续并行，不改变现有入口。",
    stage: "P1 / 工程图纸",
  },
  classic: {
    title: "把机器人管理，收进一块墨绿面板。",
    description:
      "新版控制台用侧边索引、清晰分区与稳定的数据交互，把运行状态、模型配置和自动化任务集中到同一面板。旧版继续并行，不改变现有入口。",
    stage: "P1 / 经典墨绿",
  },
} as const;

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
  const { session, mustChangePassword, login } = useAuth();
  const { theme } = useTheme();
  const introCopy = INTRO_COPY[theme];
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

  if (session && !busy) {
    return mustChangePassword ? (
      <Navigate to="/change-password" replace state={{ from }} />
    ) : (
      <Navigate to={from} replace />
    );
  }

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError("");
    setAuthProgress(0);
    setAuthComplete(false);
    try {
      const [{ mustChangePassword: pendingChange }] = await Promise.all([
        login(token, totpCode),
        delay(MIN_AUTH_MS),
      ]);
      setAuthProgress(100);
      setAuthComplete(true);
      await delay(COMPLETE_HOLD_MS);
      setToken("");
      setTotpCode("");
      clearPrefilledToken();
      navigate(pendingChange ? "/change-password" : from, {
        replace: true,
        state: pendingChange ? { from } : undefined,
      });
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
      <div className={styles.chrome} aria-hidden="true">
        <span className={`${styles.mark} ${styles.markTopLeft}`} />
        <span className={`${styles.mark} ${styles.markTopRight}`} />
        <span className={`${styles.mark} ${styles.markBottomLeft}`} />
        <span className={`${styles.mark} ${styles.markBottomRight}`} />
        <span className={styles.ticksLeft} />
        <span className={styles.ticksRight} />
        <span className={styles.rulerTop} data-cad="true" />
        <span className={styles.rulerBottom} data-cad="true" />
        <span className={styles.guideLeft} />
        <span className={styles.guideRight} />
        <span className={styles.tagTop}>● YUNBOT ACCESS · 控制台入口</span>
        <span className={styles.tagFootLeft}>● PRIVATE AREA · 凭据不落地</span>
        <span className={styles.tagFootRight}>● LOCAL SESSION · 会话随标签页</span>
      </div>

      <ThemeToggle className={styles.themeSwitch} />

      <div className={styles.stage}>
        <section className={styles.intro} aria-labelledby="beta-title">
          <div className={styles.introTop}>
            <div className={styles.introBrand}>
              <strong>YunBot</strong>
              <span className={styles.introMeta} aria-hidden="true">/ CONTROL PLANE</span>
            </div>
            <span className={styles.betaBadge}>新版 beta</span>
          </div>
          <div className={styles.introBody}>
            <svg className={styles.robot} viewBox="0 0 360 212" fill="none" stroke="currentColor" aria-hidden="true">
              <circle cx="180" cy="106" r="102" strokeDasharray="2 6" />
              <ellipse cx="180" cy="106" rx="155" ry="62" transform="rotate(-16 180 106)" />
              <path d="M12 106h336M180 0v212" strokeDasharray="4 6" />
              <g
                className={styles.robotStroke}
                strokeWidth="4"
                strokeLinecap="round"
                strokeLinejoin="round"
              >
                <path d="M180 48v26M113 104v18m134-18v18" />
                <circle cx="180" cy="44" r="6" />
                <rect x="124" y="73" width="112" height="80" rx="26" />
                <path d="M159 103v12m42-12v12m-29 15q8 6 16 0" strokeWidth="7" />
              </g>
              <path
                className={styles.robotAccent}
                d="M64 57v18m-9-9h18m210 79v26m-13-13h26"
                strokeWidth="2"
              />
            </svg>
            <svg className={styles.geo} viewBox="0 0 420 420" fill="none" stroke="currentColor" aria-hidden="true">
              <circle cx="210" cy="210" r="158" strokeDasharray="2 9" opacity="0.55" />
              <circle cx="210" cy="210" r="102" opacity="0.35" />
              <rect x="96" y="96" width="228" height="228" transform="rotate(45 210 210)" strokeWidth="1.2" />
              <rect x="146" y="146" width="128" height="128" transform="rotate(45 210 210)" strokeWidth="1" opacity="0.5" />
              <path d="M210 26v368M26 210h368" strokeDasharray="6 9" opacity="0.6" />
              <path d="M72 86h28M86 72v28M348 86h-28M334 72v28M72 334h28M86 320v28M348 334h-28M334 320v28" />
              <path d="M102 318l216-216" strokeDasharray="3 6" opacity="0.6" />
              <circle cx="210" cy="210" r="6" fill="currentColor" stroke="none" />
            </svg>
            <p className={styles.kicker}>运行状态 · 配置管理 · 自动化 · 数据维护</p>
            <h1 id="beta-title">{introCopy.title}</h1>
            <p className={styles.lede}>{introCopy.description}</p>
          </div>
          <dl className={styles.specs}>
            <div>
              <dt>入口</dt>
              <dd>/agent-beta</dd>
            </div>
            <div>
              <dt>旧版</dt>
              <dd>并行可用</dd>
            </div>
            <div>
              <dt>阶段</dt>
              <dd>{introCopy.stage}</dd>
            </div>
          </dl>
        </section>

        <section className={styles.formPanel} aria-labelledby="login-title">
          <div
            className={styles.formWrap}
          >
            <span className={styles.dimension} data-cad="true" aria-hidden="true">
              420 × AUTO
            </span>
            <div className={styles.cardBody}>
              <div className={styles.formHeading}>
                <p className={styles.welcome}>SECURE SESSION / 身份验证</p>
                <h2 id="login-title">登录 YunBot 控制台</h2>
                <p className={styles.description}>
                  输入访问密码与 2FA 验证码，换取仅当前标签页有效的会话凭证。
                </p>
              </div>

              {error ? <Alert tone="danger" title="登录未完成">{error}</Alert> : null}

              <form onSubmit={onSubmit} className={styles.form}>
                <div className={styles.fieldGroup}>
                  <div className={styles.fieldTop}>
                    <label htmlFor="login-token">访问密码</label>
                    <span className={styles.fieldEn} aria-hidden="true">ACCESS PASSWORD</span>
                  </div>
                  <div className={styles.fieldControl}>
                    <input
                      id="login-token"
                      type="password"
                      name="token"
                      placeholder="输入访问密码"
                      autoComplete="current-password"
                      spellCheck={false}
                      required
                      disabled={busy}
                      value={token}
                      onChange={(event) => setToken(event.target.value)}
                    />
                    <span className={styles.fieldTicks} aria-hidden="true" />
                  </div>
                  <small>初始密码为部署 token；首次登录后需设置新密码，之后初始 token 失效。</small>
                </div>

                <div className={styles.fieldGroup}>
                  <div className={styles.fieldTop}>
                    <div className={styles.labelRow}>
                      <label htmlFor="login-totp">2FA 验证码</label>
                      <Tooltip label="启用写入面且开启 2FA 时必填。私聊 bot 发送 /2fa 获取 6 位滚动码，/2fa off 可关闭。">
                        <button type="button" className={styles.help} aria-label="2FA 帮助">?</button>
                      </Tooltip>
                      <em>{totpRequired ? "必填" : "如启用"}</em>
                    </div>
                    <span className={styles.fieldEn} aria-hidden="true">2FA CODE</span>
                  </div>
                  <div className={styles.fieldControl}>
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
                    <span className={styles.fieldTicks} aria-hidden="true" />
                  </div>
                </div>

                <Button className={styles.submit} type="submit" variant="primary" disabled={busy || !token}>
                  {busy ? <Spinner label="正在登录" /> : null}
                  {busy ? "正在验证…" : "登录控制台"}
                </Button>
              </form>

              {busy ? (
                <LoginAuthOverlay progress={authProgress} complete={authComplete} />
              ) : null}

              <div className={styles.footer}>
                <a href="/agent-web/">← 返回旧版</a>
                <span>关闭标签页后会话清除</span>
              </div>
            </div>
          </div>
        </section>
      </div>
    </main>
  );
}
