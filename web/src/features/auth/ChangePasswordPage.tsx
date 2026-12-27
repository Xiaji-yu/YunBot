import { useEffect, useLayoutEffect, useRef, useState, type FormEvent } from "react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { Spinner } from "../../components/Spinner";
import { ThemeToggle } from "../../components/ThemeToggle";
import { useToast } from "../../components/Toast";
import {
  ApiError,
  passwordErrorMessage,
} from "../../lib/api/client";
import { resetPageReveal, staggerReveal } from "../../lib/pageReveal";
import { useAuth } from "./AuthProvider";
import styles from "./ChangePasswordPage.module.css";

const MIN_PASSWORD_LEN = 12;
const MAX_PASSWORD_LEN = 128;

function safeReturnPath(state: unknown): string {
  const raw = (state as { from?: unknown } | null)?.from;
  if (typeof raw !== "string") return "/overview";
  if (!raw.startsWith("/") || raw.startsWith("//") || raw.includes("\\")) {
    return "/overview";
  }
  for (let index = 0; index < raw.length; index += 1) {
    if (raw.charCodeAt(index) <= 0x1f) return "/overview";
  }
  if (raw.startsWith("/login") || raw.startsWith("/change-password")) {
    return "/overview";
  }
  return raw;
}

function localValidation(
  current: string,
  next: string,
  confirm: string,
): string {
  if (!current) return "请输入当前密码。";
  if (next.length < MIN_PASSWORD_LEN) return "新密码至少需要 12 个字符。";
  if (next.length > MAX_PASSWORD_LEN) return "新密码不能超过 128 个字符。";
  if (!/^[\x21-\x7e]+$/.test(next)) {
    return "新密码只能包含 ASCII 可见字符，不能含空白或控制字符。";
  }
  if (next === current) return "新密码不能与当前密码相同。";
  if (next !== confirm) return "两次输入的新密码不一致。";
  return "";
}

export function ChangePasswordPage() {
  const { session, mustChangePassword, changePassword, logout } = useAuth();
  const location = useLocation();
  const navigate = useNavigate();
  const { toast } = useToast();
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);
  const cardRef = useRef<HTMLElement>(null);

  useEffect(() => {
    document.title = "修改密码 · YunBot 控制台";
  }, []);

  useLayoutEffect(() => {
    const card = cardRef.current;
    if (!card) return;
    staggerReveal(card);
    return () => resetPageReveal(card);
  }, [session]);

  if (!session) {
    return (
      <Navigate
        to="/login"
        replace
        state={{ from: `${location.pathname}${location.search}` }}
      />
    );
  }

  const returnPath = safeReturnPath(location.state);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const validation = localValidation(
      currentPassword,
      newPassword,
      confirmPassword,
    );
    if (validation) {
      setError(validation);
      return;
    }
    setBusy(true);
    setError("");
    try {
      await changePassword(currentPassword, newPassword);
      toast(
        "访问密码已更新，其他旧会话已失效。",
        "success",
      );
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      navigate(returnPath, { replace: true });
    } catch (cause) {
      setError(passwordErrorMessage(cause));
      if (cause instanceof ApiError && cause.status === 401) {
        navigate("/login", { replace: true });
      }
    } finally {
      setBusy(false);
    }
  }

  async function onLogout() {
    if (loggingOut) return;
    setLoggingOut(true);
    try {
      await logout();
      navigate("/login", { replace: true });
    } catch {
      setError("退出失败，请检查连接后重试。");
    } finally {
      setLoggingOut(false);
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
        <span className={styles.tagTop}>● YUNBOT ACCOUNT · 账户安全</span>
        <span className={styles.tagFoot}>● PASSWORD · 本机状态文件保存</span>
      </div>

      <ThemeToggle className={styles.themeSwitch} />

      <section
        ref={cardRef}
        className={styles.card}
        aria-labelledby="change-password-title"
      >
        <header className={styles.cardBar} aria-hidden="true">
          <span>YUNBOT CONSOLE</span>
          <span>账户安全 · DWG 02</span>
        </header>
        <div className={styles.cardBody}>
          <div className={styles.cardIndex} aria-hidden="true">
            <span>02 · PASSWORD</span>
            <span>{mustChangePassword ? "首次登录 · 必须修改" : "修改密码"}</span>
          </div>

          <div className={styles.heading}>
            <p className={styles.welcome}>
              {mustChangePassword
                ? "首次登录 · INITIAL PASSWORD"
                : "密码管理 · CHANGE PASSWORD"}
            </p>
            <h1 id="change-password-title">
              {mustChangePassword ? "首次登录需修改密码" : "修改访问密码"}
            </h1>
            <p className={styles.description}>
              {mustChangePassword
                ? "初始密码仅用于首次登录。请先设置新的访问密码，再进入控制台。"
                : "输入当前密码，设置新的访问密码；修改后其他旧会话会立即失效。"}
            </p>
          </div>

          {mustChangePassword ? (
            <Alert tone="warning" title="需要先完成改密">
              新密码保存在服务端 <code>data/state/web-password.json</code>
              ，后续更新不会覆盖；请妥善保管。
            </Alert>
          ) : null}

          {error ? (
            <Alert tone="danger" title="密码未修改">
              {error}
            </Alert>
          ) : null}

          <form className={styles.form} onSubmit={onSubmit}>
            <div className={styles.field}>
              <div className={styles.fieldTop}>
                <label htmlFor="change-current-password">当前密码</label>
                <span className={styles.fieldEn} aria-hidden="true">
                  CURRENT PASSWORD
                </span>
              </div>
              <input
                id="change-current-password"
                type="password"
                name="current_password"
                placeholder={
                  mustChangePassword ? "输入初始密码" : "输入当前访问密码"
                }
                autoComplete="current-password"
                required
                disabled={busy}
                value={currentPassword}
                onChange={(event) => setCurrentPassword(event.target.value)}
              />
              <span className={styles.fieldTicks} aria-hidden="true" />
            </div>

            <div className={styles.field}>
              <div className={styles.fieldTop}>
                <label htmlFor="change-new-password">新密码</label>
                <span className={styles.fieldEn} aria-hidden="true">
                  NEW PASSWORD
                </span>
              </div>
              <input
                id="change-new-password"
                type="password"
                name="new_password"
                placeholder="至少 12 位，不含空白"
                autoComplete="new-password"
                required
                minLength={MIN_PASSWORD_LEN}
                maxLength={MAX_PASSWORD_LEN}
                disabled={busy}
                value={newPassword}
                onChange={(event) => setNewPassword(event.target.value)}
              />
              <span className={styles.fieldTicks} aria-hidden="true" />
              <small>
                12–128 位 ASCII 可见字符；保存在服务端本机状态，不随代码更新覆盖。
              </small>
            </div>

            <div className={styles.field}>
              <div className={styles.fieldTop}>
                <label htmlFor="change-confirm-password">确认新密码</label>
                <span className={styles.fieldEn} aria-hidden="true">
                  CONFIRM PASSWORD
                </span>
              </div>
              <input
                id="change-confirm-password"
                type="password"
                name="confirm_password"
                placeholder="再次输入新密码"
                autoComplete="new-password"
                required
                disabled={busy}
                value={confirmPassword}
                onChange={(event) => setConfirmPassword(event.target.value)}
              />
              <span className={styles.fieldTicks} aria-hidden="true" />
            </div>

            <Button
              className={styles.submit}
              type="submit"
              variant="primary"
              disabled={busy || !currentPassword || !newPassword || !confirmPassword}
            >
              {busy ? <Spinner label="正在保存密码" /> : null}
              {busy
                ? "正在保存…"
                : mustChangePassword
                  ? "保存新密码并进入控制台"
                  : "保存新密码"}
            </Button>
          </form>

          <div className={styles.footer}>
            {mustChangePassword ? (
              <Button
                type="button"
                variant="ghost"
                onClick={onLogout}
                disabled={busy || loggingOut}
              >
                {loggingOut ? "退出中…" : "退出登录"}
              </Button>
            ) : (
              <Button
                type="button"
                variant="ghost"
                onClick={() => navigate(returnPath)}
                disabled={busy}
              >
                ← 返回控制台
              </Button>
            )}
            <span>旧会话在改密后全部失效</span>
          </div>
        </div>
      </section>
    </main>
  );
}
