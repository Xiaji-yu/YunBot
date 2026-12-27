import { useRef, useState } from "react";
import { Alert } from "../../../components/Alert";
import { Button } from "../../../components/Button";
import { ConfigLinks } from "../../../components/ConfigLinks";
import { ConfirmDialog } from "../../../components/ConfirmDialog";
import { PageHeader } from "../../../components/PageHeader";
import { Spinner } from "../../../components/Spinner";
import { EmptyPanel, ErrorPanel, LoadingPanel } from "../../../components/StateViews";
import { useToast } from "../../../components/Toast";
import { ApiError } from "../../../lib/api/client";
import { nudgeErrorMessage, nudgeListErrorMessage } from "./api";
import { NudgeForm } from "./NudgeForm";
import { useNudgeQuery, useNudgeRunMutation, useNudgeSaveMutation } from "./queries";
import type {
  NudgeConfigPayload,
  NudgeEvent,
  NudgeRunKind,
  NudgeRunPreviewResponse,
  NudgeRunResult,
  NudgeSavePreviewResponse,
  NudgeSaveResult,
  NudgeTargetStatus,
} from "./types";
import styles from "./NudgePage.module.css";

type PendingConfirm =
  | {
      action: "save";
      config: NudgeConfigPayload;
      response: NudgeSavePreviewResponse;
      revision: string;
    }
  | {
      action: "run";
      kind: NudgeRunKind;
      target: string;
      response: NudgeRunPreviewResponse;
      revision: string;
    }

interface Notice {
  tone: "info" | "warning" | "success";
  title: string;
  message: string;
}

function pad(value: number) {
  return String(value).padStart(2, "0");
}

function formatTimestamp(ms?: number | null): string {
  if (!ms) return "—";
  const date = new Date(ms);
  if (Number.isNaN(date.getTime())) return "—";
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function formatUnix(value?: number | null): string {
  if (!value) return "—";
  const ms = value > 1_000_000_000_000 ? value : value * 1000;
  return formatTimestamp(ms);
}

function formatRecord(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  if (typeof value === "string") return value;
  if (Array.isArray(value)) return value.length ? value.map((item) => formatRecord(item)).join("、") : "—";
  if (typeof value === "object") {
    const entries = Object.entries(value as Record<string, unknown>);
    if (!entries.length) return "—";
    return entries.map(([key, item]) => `${key}: ${formatRecord(item)}`).join("、");
  }
  return String(value);
}

function isSavePreview(
  value: NudgeSavePreviewResponse | NudgeSaveResult,
): value is NudgeSavePreviewResponse {
  return "need_confirm" in value && Boolean(value.need_confirm);
}

function isSaveResult(
  value: NudgeSavePreviewResponse | NudgeSaveResult,
): value is NudgeSaveResult {
  return "ok" in value && Boolean(value.ok);
}

function isRunPreview(
  value: NudgeRunPreviewResponse | NudgeRunResult,
): value is NudgeRunPreviewResponse {
  return "need_confirm" in value && Boolean(value.need_confirm);
}

function isRunResult(
  value: NudgeRunPreviewResponse | NudgeRunResult,
): value is NudgeRunResult {
  return "ok" in value && Boolean(value.ok);
}

function isUncertainError(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 0 || error.status >= 500);
}

function isStaleRevisionError(error: unknown): boolean {
  return error instanceof ApiError && error.detail === "stale_revision";
}

function isTargetChangedError(error: unknown): boolean {
  return error instanceof ApiError && error.detail === "target_changed";
}

function saveRevision(response: NudgeSavePreviewResponse): string {
  return response.revision || response.preview.revision || "";
}

function runRevision(response: NudgeRunPreviewResponse): string {
  return response.revision || response.preview.revision || "";
}

function classifyRunResult(result: string): Notice {
  if (result.includes("retry_scheduled") || result.includes("已安排重试") || result.includes("已顺延重试")) {
    return {
      tone: "info",
      title: "投递失败，已安排重试",
      message: `服务端返回：${result}。服务端已确认本次投递失败并安排后续重试；这不是结果不确定，未确认送达的消息不会自动重发。`,
    };
  }
  if (result.includes("不确定")) {
    return {
      tone: "warning",
      title: "投递结果不确定",
      message: `服务端返回：${result}。系统不会自动重发；请刷新目标投递状态与记录核对。`,
    };
  }
  if (result.includes("已发送")) {
    return { tone: "success", title: "试发已发送", message: result };
  }
  if (result.includes("失败")) {
    return {
      tone: "warning",
      title: "投递失败",
      message: `服务端返回：${result}。不会自动重发，可刷新核对状态。`,
    };
  }
  return {
    tone: "info",
    title: "试发未发送（已跳过）",
    message: `服务端返回：${result}。未自动重发。`,
  };
}

function eventKind(event: NudgeEvent): string {
  return typeof event.kind === "string" && event.kind ? event.kind : "—";
}

function eventTarget(event: NudgeEvent): string {
  return typeof event.target === "string" && event.target ? event.target : "—";
}

function eventKey(event: NudgeEvent): string {
  const id = typeof event.id === "string" || typeof event.id === "number" ? String(event.id) : "";
  const at = typeof event.at === "number" ? event.at : "";
  return `${eventTarget(event)}:${id || `${eventKind(event)}:${at}`}`;
}

function eventTimestamp(event: NudgeEvent): string {
  const raw = typeof event.next_trigger === "number"
    ? event.next_trigger
    : typeof event.at === "number"
      ? event.at
      : 0;
  return formatUnix(raw || null);
}

function eventAsked(event: NudgeEvent): string {
  if (typeof event.asked === "number") return `已问 ${event.asked} 次`;
  if (typeof event.asked === "boolean") return event.asked ? "已问" : "未问";
  if (typeof event.asked === "string" && event.asked) return `已问 ${event.asked} 次`;
  return "";
}

function TargetCard({ target }: { target: NudgeTargetStatus }) {
  const enabled = target.enabled !== false;
  return (
    <article className={styles.targetCard} aria-label={`目标 ${target.target}`}>
      <div className={styles.targetHeader}>
        <span className={`${styles.badge} ${enabled ? styles.badgeActive : ""}`}>
          {enabled ? "启用" : "已停用"}
        </span>
        <h3 className="mono">{target.target}</h3>
      </div>
      <dl className={styles.facts}>
        <div><dt>下次运行</dt><dd>{formatUnix(target.next_run)}</dd></div>
        <div><dt>未回复</dt><dd>{target.unanswered ?? 0}</dd></div>
        <div><dt>上次类型</dt><dd>{target.last_kind || "—"}</dd></div>
        <div><dt>上次发送</dt><dd>{formatUnix(target.last_sent_at)}</dd></div>
        <div><dt>跳过原因</dt><dd>{target.last_skip_reason || "—"}</dd></div>
        <div><dt>暂停至</dt><dd>{formatUnix(target.pause_until)}</dd></div>
        <div><dt>等待状态</dt><dd>{target.paused_until_user ? "等你先开口" : "—"}</dd></div>
        <div><dt>停用原因</dt><dd>{target.disabled_reason || "—"}</dd></div>
        <div><dt>计数</dt><dd>{formatRecord(target.counts)}</dd></div>
        <div><dt>失败</dt><dd>{formatRecord(target.failures)}</dd></div>
      </dl>
    </article>
  );
}

export function NudgePage() {
  const query = useNudgeQuery();
  const saveMutation = useNudgeSaveMutation();
  const runMutation = useNudgeRunMutation();
  const { toast } = useToast();

  const [formOpen, setFormOpen] = useState(false);
  const [formRevision, setFormRevision] = useState("");
  const [formError, setFormError] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [pending, setPending] = useState<PendingConfirm | null>(null);
  const [confirmError, setConfirmError] = useState("");
  const [notice, setNotice] = useState<Notice | null>(null);
  const [savedBackup, setSavedBackup] = useState<string | null | undefined>(undefined);
  const [runUncertain, setRunUncertain] = useState(false);
  const runLockRef = useRef(false);
  const confirmLockRef = useRef(false);
  const saveLockRef = useRef(false);

  async function beginSave(config: NudgeConfigPayload) {
    if (runLockRef.current) {
      setFormError("试发请求正在处理中，请等待当前确认完成后再保存。");
      return;
    }
    if (saveLockRef.current) {
      setFormError("保存请求正在处理中，请等待当前确认完成。");
      return;
    }
    saveLockRef.current = true;
    if (formRevision !== data.revision) {
      setFormError("配置版本已变化，请关闭并重新打开表单后再保存。");
      return;
    }
    setFormError("");
    setError("");
    setBusy("save-preview");
    try {
      const response = await saveMutation.mutateAsync({ config, revision: data.revision });
      if (isSaveResult(response)) {
        setFormOpen(false);
        setFormRevision("");
        setSavedBackup(response.backup ?? null);
        const message = response.backup ? `已保存（旧配置已备份 ${response.backup}）` : "已保存";
        toast(message, "success");
        return;
      }
      if (!isSavePreview(response)) throw new Error("确认响应异常，请刷新后重试。");
      const revision = saveRevision(response);
      if (data.revision && revision !== data.revision) {
        throw new ApiError(409, "stale_revision");
      }
      setConfirmError("");
      setPending({ action: "save", config, response, revision });
    } catch (cause) {
      const message = nudgeErrorMessage(cause);
      setFormError(message);
      toast(message, "error");
    } finally {
      saveLockRef.current = false;
      setBusy("");
    }
  }

  async function beginRun(kind: NudgeRunKind) {
    if (runUncertain) {
      setError("上次试发结果不确定；为避免重复发送已禁用试发，请刷新核对目标状态后显式解除。");
      return;
    }
    if (runLockRef.current || pending?.action === "run") {
      setError("试发请求正在处理中，请等待当前确认完成，不要重复发起。");
      return;
    }
    const target = config.targets?.[0] || "";
    if (!target) {
      setError("尚未配置试发目标，请先编辑配置并保存。");
      return;
    }
    runLockRef.current = true;
    setError("");
    setBusy(`run-preview-${kind}`);
    try {
      const response = await runMutation.mutateAsync({ kind, target, revision: data.revision });
      if (isRunResult(response)) {
        runLockRef.current = false;
        setNotice(classifyRunResult(response.result || "已触发"));
        toast(response.result || "已触发", "info");
        return;
      }
      if (!isRunPreview(response)) throw new Error("确认响应异常，请刷新后重试。");
      const revision = runRevision(response);
      if (response.preview.target !== target || (data.revision && revision !== data.revision)) {
        throw new ApiError(409, data.revision && revision !== data.revision ? "stale_revision" : "target_changed");
      }
      setConfirmError("");
      setPending({ action: "run", kind, target: response.preview.target, response, revision });
    } catch (cause) {
      runLockRef.current = false;
      const message = nudgeErrorMessage(cause);
      setError(message);
      toast(message, "error");
    } finally {
      setBusy("");
    }
  }

  async function confirmPending() {
    if (!pending || confirmLockRef.current) return;
    if (pending.action === "save" && data.revision !== pending.revision) {
      setConfirmError("配置版本已变化，本次确认已阻止；请取消并基于最新配置重新发起。");
      return;
    }
    if (pending.action === "run" && (firstTarget !== pending.target || data.revision !== pending.revision)) {
      setConfirmError("配置目标或版本已变化，本次确认已阻止；请取消并基于最新配置重新发起。");
      return;
    }
    confirmLockRef.current = true;
    setBusy("confirm");
    setConfirmError("");
    try {
      if (pending.action === "save") {
        const response = await saveMutation.mutateAsync({
          config: pending.config,
          confirm_token: pending.response.confirm_token,
          confirm_nonce: pending.response.confirm_nonce,
          revision: pending.revision,
        });
        if (!isSaveResult(response)) throw new Error("确认结果异常，请刷新后重试。");
        setPending(null);
        setFormOpen(false);
        setFormRevision("");
        setFormError("");
        setSavedBackup(response.backup ?? null);
        const message = response.backup ? `已保存（旧配置已备份 ${response.backup}）` : "已保存";
        toast(message, "success");
        return;
      }

      const response = await runMutation.mutateAsync({
        kind: pending.kind,
        target: pending.target,
        revision: pending.revision,
        confirm_token: pending.response.confirm_token,
        confirm_nonce: pending.response.confirm_nonce,
      });
      if (!isRunResult(response)) throw new Error("确认结果异常，请刷新后重试。");
      const result = response.result || "已触发";
      runLockRef.current = false;
      setPending(null);
      const classified = classifyRunResult(result);
      if (result.includes("不确定")) setRunUncertain(true);
      setNotice(classified);
      toast(result, classified.tone === "success" ? "success" : classified.tone === "warning" ? "error" : "info");
    } catch (cause) {
      if (isStaleRevisionError(cause) || isTargetChangedError(cause)) {
        if (pending.action === "run") runLockRef.current = false;
        setPending(null);
        if (pending.action === "save") {
          setFormOpen(false);
          setFormRevision("");
        }
        setError(nudgeErrorMessage(cause));
        toast(nudgeErrorMessage(cause), "error");
        void query.refetch();
        return;
      }
      if (pending.action === "run" && isUncertainError(cause)) {
        runLockRef.current = false;
        setRunUncertain(true);
        setPending(null);
        setNotice({
          tone: "warning",
          title: "试发结果不确定",
          message:
            "请求可能已在服务端发起并投递，当前无法确认是否送达。已停止自动重发并禁用试发；请刷新目标投递状态与投递记录核对后，再显式解除禁用。",
        });
        toast("试发结果不确定，请刷新核对，不会自动重发。", "error");
        return;
      }
      setConfirmError(nudgeErrorMessage(cause));
    } finally {
      confirmLockRef.current = false;
      setBusy("");
    }
  }

  function cancelPending() {
    if (confirmLockRef.current) return;
    if (pending?.action === "run") runLockRef.current = false;
    setPending(null);
    setConfirmError("");
  }

  if (query.isPending && !query.data) return <LoadingPanel label="正在读取主动联系状态…" />;
  if (!query.data && query.isError) {
    return (
      <ErrorPanel
        title="主动联系状态读取失败"
        message={nudgeListErrorMessage(query.error)}
        onRetry={() => void query.refetch()}
      />
    );
  }
  if (!query.data) {
    return (
      <EmptyPanel
        title="暂无主动联系数据"
        description="服务端尚未返回主动联系状态，请稍后刷新。"
      />
    );
  }

  const data = query.data;
  const config = data.config;
  const targets = data.targets ?? [];
  const hotspot = data.hotspot ?? {};
  const events = data.events ?? [];
  const available = Boolean(data.available);
  const firstTarget = config.targets?.[0] || "";
  const formStale = formOpen && formRevision !== data.revision;
  const saveRevisionChanged = pending?.action === "save" && data.revision !== pending.revision;
  const runBindingChanged = pending?.action === "run"
    && (firstTarget !== pending.target || data.revision !== pending.revision);

  const savePreview = pending?.action === "save" ? pending.response.preview : null;

  return (
    <div className={styles.page}>
      <PageHeader
        code="08"
        title="主动联系"
        description="配置主动搭话、静默与预算，并查看目标投递、热点与记忆事件状态；写操作走两段确认。"
        actions={
          <>
            <Button
              type="button"
              variant="secondary"
              onClick={() => void query.refetch()}
              disabled={query.isFetching}
            >
              {query.isFetching ? <Spinner label="正在刷新" /> : null}
              刷新状态
            </Button>
            <Button
              type="button"
              variant="primary"
              onClick={() => {
                setFormError("");
                setError("");
                setFormRevision(data.revision);
                setFormOpen(true);
              }}
              disabled={Boolean(busy) || pending?.action === "run"}
            >
              编辑配置
            </Button>
          </>
        }
      />

      <ConfigLinks links={[{ to: "/settings?cluster=nudge", label: "主动联系配置" }]} />

      {query.isError ? (
        <Alert tone="warning" title="自动刷新失败">
          当前显示上次成功读取的数据；正在编辑的草稿不会被清除，请稍后重试或点击「刷新状态」。
        </Alert>
      ) : null}
      {data.env_overrides?.length ? (
        <Alert tone="info" title="环境变量覆盖生效中">
          以下字段当前被环境变量覆盖：{data.env_overrides.join("、")}。页面展示有效值；保存时未修改的字段会保留配置文件中的原值。
        </Alert>
      ) : null}
      {!available ? (
        <Alert tone="warning" title="服务尚未注册">
          启动时目标列表为空，服务未注册：填好目标 QQ 保存后还需重启一次 bot 才会注册；之后改参数即时生效；未启用不会发消息。
        </Alert>
      ) : null}
      {!config.enabled ? (
        <Alert tone="info" title="总开关当前关闭">
          自动主动联系不会发送消息；手动试发仍会真实发送一条私聊消息，且忽略静默、晚睡与活跃保护。
        </Alert>
      ) : null}
      {error ? <Alert tone="danger" title="操作未完成">{error}</Alert> : null}
      {savedBackup !== undefined ? (
        <Alert tone="success" title="配置已保存">
          下一次 tick 生效，保存本身不会发送消息。
          {savedBackup ? ` 旧配置已备份为 ${savedBackup}。` : " 本次没有旧配置需要备份。"}
        </Alert>
      ) : null}
      {notice ? (
        <Alert tone={notice.tone} title={notice.title}>
          {notice.message}
        </Alert>
      ) : null}
      {runUncertain ? (
        <Alert tone="warning" title="试发结果不确定，已禁用试发">
          为避免重复发送，需先核对目标投递状态与投递记录。核对完成后可显式解除禁用。
          <div className={styles.runActions}>
            <Button
              type="button"
              variant="secondary"
              onClick={() => {
                setRunUncertain(false);
                void query.refetch();
              }}
            >
              我已核对，刷新并解除试发禁用
            </Button>
          </div>
        </Alert>
      ) : null}

      <section className={styles.statusGrid} aria-label="主动联系状态">
        <article className={styles.statusCard}>
          <span className="mono">SERVICE / STATE</span>
          <strong>{available ? (config.enabled ? "运行中" : "总开关关闭") : "未注册（需重启）"}</strong>
          <p>服务：{available ? "已注册" : "未注册"} · 总开关：{config.enabled ? "开启" : "关闭"}</p>
          <small>每 10 秒自动刷新（仅页面可见时）</small>
        </article>
        <article className={styles.statusCard}>
          <span className="mono">QUIET / RHYTHM</span>
          <strong>{config.quiet_start || "—"}–{config.quiet_end || "—"}</strong>
          <p>晚睡判定 {config.late_night_after || "—"} · 晚睡保护 {config.late_night_extra_seconds}s</p>
          <small>活跃保护 {config.min_idle_seconds}s · 检查间隔 {config.tick_seconds}s</small>
        </article>
        <article className={styles.statusCard}>
          <span className="mono">BUDGET / LIMITS</span>
          <strong>普通 {config.daily_cap_normal} / 总 {config.max_daily_total}</strong>
          <p>正文上限 {config.max_chars} 字 · 未回复上限 {config.max_unanswered}</p>
          <small>首条 {config.first_min_seconds}–{config.first_max_seconds}s · 第二条 {config.second_delay_seconds}s</small>
        </article>
        <article className={styles.statusCard}>
          <span className="mono">HOT / EVENTS</span>
          <strong>热点{config.hot_topics ? "开" : "关"} · 事件{config.memory_events ? "开" : "关"}</strong>
          <p>目标 {config.targets?.length ?? 0} 个 · 问候/告别第 {config.goodbye_after_days} 天</p>
          <small>「在忙」暂停 {config.busy_pause_seconds}s · 称呼 {config.nickname || "从长期事实取"}</small>
        </article>
      </section>

      <section className={styles.section} aria-labelledby="nudge-targets-heading">
        <div className={styles.sectionHeading}>
          <div>
            <span className="mono">DELIVERY / TARGETS</span>
            <h2 id="nudge-targets-heading">目标投递状态</h2>
            <p>每 10 秒自动刷新（仅页面可见时）；展示预算、未回复与暂停/停用状态。</p>
          </div>
        </div>
        {targets.length === 0 ? (
          <EmptyPanel
            title="还没有配置目标"
            description="打开「编辑配置」填写 private:<QQ号> 并保存；保存后还需重启一次 bot 才会注册服务。"
          />
        ) : (
          <div className={styles.targetList}>
            {targets.map((target) => (
              <TargetCard key={target.target} target={target} />
            ))}
          </div>
        )}
      </section>

      <section className={styles.section} aria-labelledby="nudge-insight-heading">
        <div className={styles.sectionHeading}>
          <div>
            <span className="mono">HOTSPOT / MEMORY EVENTS</span>
            <h2 id="nudge-insight-heading">热点与记忆事件</h2>
            <p>热点轮询状态与待问的记忆事件；配置变更保存后下一次 tick 生效。</p>
          </div>
        </div>
        <div className={styles.insightGrid}>
          <article className={styles.panel} aria-label="热点状态">
            <h3>热点</h3>
            {hotspot.enabled ? (
              <dl className={styles.facts}>
                <div><dt>本周</dt><dd>{hotspot.week || "—"}</dd></div>
                <div><dt>候选池</dt><dd>{hotspot.pending ?? 0}（爆点 {hotspot.breaking ?? 0}）</dd></div>
                <div><dt>今日轮询</dt><dd>{hotspot.polls_today ?? 0}</dd></div>
                <div><dt>上次轮询</dt><dd>{formatUnix(hotspot.last_poll)}</dd></div>
              </dl>
            ) : (
              <p className={styles.muted}>未开启（hot_topics=false）</p>
            )}
          </article>
          <article className={styles.panel} aria-label="记忆事件">
            <h3>记忆事件</h3>
            {events.length === 0 ? (
              <p className={styles.muted}>没有待问的事件</p>
            ) : (
              <ul className={styles.eventList}>
                {events.map((event) => {
                  const asked = eventAsked(event);
                  return (
                    <li key={eventKey(event)}>
                      <span className={styles.eventKind}>{eventKind(event)}</span>
                      <span className={styles.eventTarget}>目标 {eventTarget(event)}</span>
                      <span>下次触发 {eventTimestamp(event)}</span>
                      {asked ? <span>{asked}</span> : null}
                    </li>
                  );
                })}
              </ul>
            )}
          </article>
        </div>
      </section>

      <section className={styles.section} aria-labelledby="nudge-run-heading">
        <div className={styles.sectionHeading}>
          <div>
            <span className="mono">MANUAL / RUN</span>
            <h2 id="nudge-run-heading">手动试发</h2>
            <p>
              会立刻往配置中第一个目标{firstTarget ? `（${firstTarget}）` : ""}发一条私聊消息，忽略静默/晚睡/活跃保护；发送非幂等，结果不确定时不会自动重发。
            </p>
          </div>
          <div className={styles.runActions}>
            <Button
              type="button"
              variant="secondary"
              onClick={() => void beginRun("normal")}
              disabled={!available || !firstTarget || Boolean(busy) || pending?.action === "run" || runUncertain}
              aria-label="立即试发一条"
            >
              {busy === "run-preview-normal" ? <Spinner label="正在请求确认" /> : null}
              立即试发一条
            </Button>
            <Button
              type="button"
              variant="secondary"
              onClick={() => void beginRun("goodbye")}
              disabled={!available || !firstTarget || Boolean(busy) || pending?.action === "run" || runUncertain}
              aria-label="试发告别"
            >
              {busy === "run-preview-goodbye" ? <Spinner label="正在请求确认" /> : null}
              试发告别
            </Button>
          </div>
        </div>
        {!available ? (
          <Alert tone="warning" title="服务未注册，暂不可试发">
            需要先在配置中填写目标 QQ 并保存，然后重启一次 bot 注册服务，之后才能手动试发。
          </Alert>
        ) : null}
      </section>

      <section className={styles.section} aria-labelledby="nudge-config-summary-heading">
        <div className={styles.sectionHeading}>
          <div>
            <span className="mono">CONFIG / SUMMARY</span>
            <h2 id="nudge-config-summary-heading">当前配置摘要</h2>
            <p>保存后下一次 tick 生效，改前自动备份；完整 42 项参数在「编辑配置」中修改。</p>
          </div>
          <Button type="button" variant="secondary" onClick={() => {
            setFormError("");
            setFormRevision(data.revision);
            setFormOpen(true);
          }} disabled={Boolean(busy) || pending?.action === "run"}>
            编辑配置
          </Button>
        </div>
        <dl className={styles.configFacts}>
          <div><dt>目标</dt><dd>{config.targets?.length ? config.targets.join("、") : "未配置"}</dd></div>
          <div><dt>静默</dt><dd>{config.quiet_start || "—"}–{config.quiet_end || "—"}</dd></div>
          <div><dt>每日预算</dt><dd>普通 {config.daily_cap_normal} / 总上限 {config.max_daily_total}</dd></div>
          <div><dt>正文上限</dt><dd>{config.max_chars} 字</dd></div>
          <div><dt>首条间隔</dt><dd>{config.first_min_seconds}–{config.first_max_seconds}s</dd></div>
          <div><dt>第二条间隔</dt><dd>{config.second_delay_seconds}s</dd></div>
          <div><dt>告别/未回复</dt><dd>第 {config.goodbye_after_days} 天 / 上限 {config.max_unanswered}</dd></div>
          <div><dt>热点/事件</dt><dd>热点{config.hot_topics ? "开" : "关"} / 事件{config.memory_events ? "开" : "关"}</dd></div>
          <div><dt>称呼</dt><dd>{config.nickname || "从长期事实取"}</dd></div>
        </dl>
      </section>

      {formOpen ? (
        <NudgeForm
          config={config}
          busy={Boolean(busy)}
          targetsLocked={pending?.action === "run"}
          submitDisabled={Boolean(busy) || pending?.action === "run" || saveRevisionChanged || formStale}
          error={formStale ? "配置版本已变化，请关闭并重新打开表单后再保存。" : formError}
          onClose={() => {
            setFormOpen(false);
            setFormRevision("");
            setFormError("");
          }}
          onSubmit={(nextConfig) => void beginSave(nextConfig)}
        />
      ) : null}

      <ConfirmDialog
        open={pending !== null}
        title={
          pending?.action === "save"
            ? "确认写入主动联系配置"
            : pending?.kind === "goodbye"
              ? "确认试发告别"
              : "确认立即试发一条"
        }
        summary={
          pending?.action === "save"
            ? "保存后下一次 tick 生效，保存本身不会发送消息。"
            : `会立刻往本次确认已冻结的目标（${pending?.target ?? "（未配置目标）"}）发一条${pending?.kind === "goodbye" ? "告别" : "普通搭话"}私聊消息。`
        }
        confirmLabel={
          saveRevisionChanged || runBindingChanged
            ? "取消并重新发起"
            : pending?.action === "save"
              ? "确认保存"
              : pending?.kind === "goodbye"
                ? "确认发送告别"
                : "确认发送"
        }
        tone="primary"
        busy={busy === "confirm"}
        error={confirmError}
        warning={
          pending?.action === "save"
            ? saveRevisionChanged
              ? "检测到配置版本已变化。本次确认已阻止，请取消后基于最新配置重新发起。"
              : savedBackup !== undefined
                ? "修改前会自动备份当前配置。"
                : "保存会覆盖写入配置（修改前会自动备份旧配置）；不会立即发送消息。"
            : runBindingChanged
              ? "检测到配置目标或版本已变化。本次确认仍冻结显示原目标与版本；后端会拒绝旧确认，请取消后重新发起。"
              : "会立刻往你私聊发一条消息（忽略静默/晚睡/活跃保护），只发送给本次冻结目标；发送非幂等，结果不确定时不会自动重发。"
        }
        onCancel={cancelPending}
        onConfirm={() => saveRevisionChanged || runBindingChanged ? cancelPending() : void confirmPending()}
      >
        {pending?.action === "save" && savePreview ? (
          <>
            <dl className={styles.preview}>
              <div><dt>总开关</dt><dd>{savePreview.enabled ? "开启" : "关闭"}</dd></div>
              <div><dt>目标</dt><dd>{savePreview.targets?.length ? savePreview.targets.join("、") : "—"}</dd></div>
              <div><dt>版本</dt><dd className="mono">{pending.revision}</dd></div>
              <div><dt>静默</dt><dd>{savePreview.quiet || "—"}</dd></div>
              <div><dt>热点</dt><dd>{savePreview.hot_topics ? "开" : "关"}</dd></div>
              <div><dt>事件</dt><dd>{savePreview.memory_events ? "开" : "关"}</dd></div>
              <div><dt>正文上限</dt><dd>{savePreview.max_chars} 字</dd></div>
            </dl>
            <p className={styles.expiry}>
              确认凭证 {pending.response.expires_in} 秒内有效；过期或已使用后需要重新发起。
            </p>
          </>
        ) : null}
        {pending?.action === "run" ? (
          <>
            <dl className={styles.preview}>
              <div><dt>试发类型</dt><dd>{pending.kind === "goodbye" ? "告别" : "普通搭话"}</dd></div>
              <div><dt>投递目标（本次冻结）</dt><dd>{pending.target}</dd></div>
              <div><dt>版本（本次冻结）</dt><dd className="mono">{pending.revision}</dd></div>
              <div>
                <dt>副作用</dt>
                <dd>真实私聊发送；normal 会清理未回复/暂停状态，goodbye 会设置等待并触发告别。</dd>
              </div>
            </dl>
            <p className={styles.expiry}>
              确认凭证 {pending.response.expires_in} 秒内有效；过期或已使用后需要重新发起。
            </p>
          </>
        ) : null}
      </ConfirmDialog>
    </div>
  );
}
