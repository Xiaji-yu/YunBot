import { useEffect, useRef, useState } from "react";
import { Alert } from "../../../components/Alert";
import { Button } from "../../../components/Button";
import { ConfirmDialog } from "../../../components/ConfirmDialog";
import { PageHeader } from "../../../components/PageHeader";
import { Spinner } from "../../../components/Spinner";
import { EmptyPanel, ErrorPanel, LoadingPanel } from "../../../components/StateViews";
import { useToast } from "../../../components/Toast";
import { ApiError } from "../../../lib/api/client";
import {
  cronErrorMessage,
  cronListErrorMessage,
  getCronDetail,
} from "./api";
import {
  CronForm,
  createCronFormState,
  editCronJobState,
  editReminderState,
  type CronEditorState,
} from "./CronForm";
import { useCronConfirmMutation, useCronPreviewMutation, useCronQuery } from "./queries";
import {
  CRON_DEFAULT_TIME_ZONE,
  cronTimeZoneLabel,
  formatCronSeconds,
  formatCronTimestamp,
} from "./time";
import type {
  CronConfirmInput,
  CronJobMetadata,
  CronKind,
  CronListData,
  CronPayload,
  CronPreviewInput,
  CronPreviewResponse,
  CronReminderMetadata,
} from "./types";
import styles from "./CronPage.module.css";

interface PendingConfirm {
  action: "save" | "toggle" | "run" | "delete";
  taskName: string;
  id?: string;
  kind?: CronKind;
  enabled?: boolean;
  payload?: CronPayload;
  response: CronPreviewResponse;
  revision: string;
  title: string;
  summary: string;
  confirmLabel: string;
  tone: "primary" | "danger";
  warning?: string;
}

interface Notice {
  tone: "info" | "warning";
  title: string;
  message: string;
}

type LocalRunStatus = "running" | "uncertain";

interface TargetRunSummary {
  target: string;
  status: string;
  errorType?: string;
}

function jobRunStatus(job: CronJobMetadata): string {
  const nested = typeof job.last_run?.status === "string" ? job.last_run.status : "";
  return nested || job.last_status || "";
}

function lastStatusLabel(status?: string): string {
  switch (status) {
    case "ok":
      return "成功";
    case "partial":
      return "部分成功";
    case "uncertain":
      return "结果不确定";
    case "failed":
      return "失败";
    case "running":
      return "运行中";
    case "":
    case undefined:
      return "—";
    default:
      return status;
  }
}

function targetStatusLabel(status: string): string {
  switch (status) {
    case "sent": return "已发送";
    case "failed": return "失败";
    case "uncertain": return "结果不确定（不重发）";
    case "blocked": return "已阻止";
    case "pending": return "待执行";
    case "sending": return "发送中";
    case "not_attempted": return "未尝试";
    case "": return "未知";
    default: return "未知";
  }
}

function targetErrorLabel(errorType?: string): string {
  switch (errorType) {
    case "invalid_target": return "目标格式无效";
    case "target_denied": return "目标未授权";
    case "budget_exhausted": return "打扰预算已用尽";
    case "empty_output": return "执行结果为空";
    case "state_write_failed": return "状态写入失败";
    case "target_revoked": return "目标已撤销";
    case "delivery_uncertain": return "投递结果不确定";
    case "delivery_failed": return "投递失败";
    case "delivery_unknown": return "投递结果未知";
    case "agent_turn_cancelled": return "执行已取消";
    case undefined: return "";
    default: return "执行或投递异常";
  }
}

function redactTarget(target: string): string {
  const match = /^(private|group):([0-9]{5,12})$/.exec(target);
  if (!match) return "（目标已脱敏）";
  const [, kind, ident] = match;
  const edge = ident.length > 6 ? 2 : 1;
  return `${kind}:${ident.slice(0, edge)}***${ident.slice(-edge)}`;
}

function lastRunTargets(job: CronJobMetadata): TargetRunSummary[] {
  const raw = job.last_run?.targets;
  if (Array.isArray(raw)) {
    return raw.flatMap((entry, index) => {
      if (!entry || typeof entry !== "object") return [];
      const target = typeof entry.target === "string" && entry.target ? entry.target : `目标 ${index + 1}`;
      return [{
        target,
        status: typeof entry.status === "string" ? entry.status : "",
        errorType: typeof entry.errorType === "string" ? entry.errorType : undefined,
      }];
    });
  }
  if (!raw || typeof raw !== "object") return [];
  return Object.entries(raw).flatMap(([target, entry]) => {
    if (!entry || typeof entry !== "object") return [];
    return [{
      target,
      status: typeof entry.status === "string" ? entry.status : "",
      errorType: typeof entry.errorType === "string" ? entry.errorType : undefined,
    }];
  });
}

function jobTargets(job: CronJobMetadata): string[] {
  return job.targets && job.targets.length ? job.targets : job.to ? [job.to] : [];
}

function runBlockedReason(job: CronJobMetadata, localStatus?: LocalRunStatus): string {
  const status = localStatus ?? jobRunStatus(job);
  if (status === "running") {
    return "上次运行仍在进行或刚发起，试跑已禁用；请等待完成并刷新核对，不要重复发起。";
  }
  if (status === "partial") {
    return "上次运行部分成功。为避免已成功的目标重复收件，禁止整轮重跑；请刷新并核对逐目标结果后再处理。";
  }
  if (status === "uncertain") {
    return "上次投递结果不确定。为避免重复发送，试跑已禁用；请刷新并核对投递状态，系统不会自动重发。";
  }
  return "";
}

function isUncertainError(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 0 || error.status >= 500);
}

function isStaleRevisionError(error: unknown): boolean {
  return error instanceof ApiError && error.detail === "stale_revision";
}

function isJobRunningError(error: unknown): boolean {
  return error instanceof ApiError && error.detail === "job_running";
}

function previewRevision(response: CronPreviewResponse): string {
  return response.revision || response.preview.revision || "";
}

function reconcileLocalRunStatus(
  prev: Record<string, LocalRunStatus>,
  latest: CronListData,
): Record<string, LocalRunStatus> {
  const next = { ...prev };
  let changed = false;
  for (const [id, local] of Object.entries(prev)) {
    const job = latest.jobs.find((item) => item.id === id);
    if (!job) {
      delete next[id];
      changed = true;
      continue;
    }
    const status = jobRunStatus(job);
    if (status !== "running" && status !== "uncertain" && status !== "partial") {
      // 服务端终态：本地 running/uncertain 覆盖状态必须清除（M30）。
      delete next[id];
      changed = true;
    } else if (local === "running" && status !== "running") {
      // 服务端已经推进到 partial/uncertain：改由服务端状态展示并阻止重跑。
      delete next[id];
      changed = true;
    }
  }
  return changed ? next : prev;
}

export function CronPage() {
  const query = useCronQuery();
  const previewMutation = useCronPreviewMutation();
  const confirmMutation = useCronConfirmMutation();
  const { toast } = useToast();

  const [editor, setEditor] = useState<CronEditorState | null>(null);
  const [formError, setFormError] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [pending, setPending] = useState<PendingConfirm | null>(null);
  const [confirmError, setConfirmError] = useState("");
  const [notice, setNotice] = useState<Notice | null>(null);
  const [localRunStatus, setLocalRunStatus] = useState<Record<string, LocalRunStatus>>({});
  const runLockRef = useRef(false);
  const confirmLockRef = useRef(false);
  const detailLockRef = useRef(false);
  const saveLockRef = useRef(false);

  function markLocalRun(id: string, status: LocalRunStatus) {
    setLocalRunStatus((prev) => ({ ...prev, [id]: status }));
  }

  async function refreshCron() {
    const result = await query.refetch();
    const latest = result.data;
    if (!latest) return;
    setLocalRunStatus((prev) => reconcileLocalRunStatus(prev, latest));
  }

  useEffect(() => {
    if (!query.data) return;
    const timer = window.setTimeout(() => {
      setLocalRunStatus((prev) => reconcileLocalRunStatus(prev, query.data));
    }, 0);
    return () => window.clearTimeout(timer);
  }, [query.data]);

  async function beginSave(payload: CronPayload) {
    if (saveLockRef.current) {
      setFormError("保存请求正在处理中，请等待当前确认完成。");
      return;
    }
    saveLockRef.current = true;
    setFormError("");
    setError("");
    setBusy("save-preview");
    try {
      const response = await previewMutation.mutateAsync(payload);
      const revision = previewRevision(response);
      if (payload.revision && revision !== payload.revision) {
        throw new ApiError(409, "stale_revision");
      }
      setConfirmError("");
      setPending({
        action: "save",
        taskName: response.preview.name || payload.name,
        payload,
        response,
        revision,
        title: "确认保存定时任务",
        summary: "请核对服务端规范化后的调度与投递目标；确认后才会写入任务。保存本身不会立即发送消息。",
        confirmLabel: "确认保存",
        tone: "primary",
        warning:
          payload.kind === "reminder"
            ? "提醒保存后到点投递固定文本，不走 LLM。"
            : payload.trusted
              ? "trusted 任务会以超管权限真实执行引擎/工具；保存后到点自动执行。"
              : "保存后到点会真实执行引擎/工具并投递结果。",
      });
    } catch (cause) {
      const message = cronErrorMessage(cause);
      setFormError(message);
      toast(message, "error");
    } finally {
      saveLockRef.current = false;
      setBusy("");
    }
  }

  async function beginToggle(job: CronJobMetadata, enabled: boolean) {
    const input: CronPreviewInput = { action: "toggle", kind: "agent_turn", id: job.id, enabled, revision: job.revision };
    setError("");
    setBusy(`toggle:${job.id}`);
    try {
      const response = await previewMutation.mutateAsync(input);
      const revision = previewRevision(response);
      if (job.revision && revision !== job.revision) {
        throw new ApiError(409, "stale_revision");
      }
      setConfirmError("");
      setPending({
        action: "toggle",
        taskName: job.name,
        id: job.id,
        enabled,
        response,
        revision,
        title: enabled ? "确认启用任务" : "确认停用任务",
        summary: `任务：${job.name}（${job.id}）`,
        confirmLabel: enabled ? "确认启用" : "确认停用",
        tone: "primary",
        warning: enabled
          ? "启用后到点自动执行并投递。"
          : "停用后不再自动执行，可随时重新启用。",
      });
    } catch (cause) {
      const message = cronErrorMessage(cause);
      setError(message);
      toast(message, "error");
    } finally {
      setBusy("");
    }
  }

  async function beginRun(job: CronJobMetadata) {
    if (runLockRef.current || pending?.action === "run") {
      setError("试跑请求正在处理中，请等待当前确认完成，不要重复发起。");
      return;
    }
    const blockedReason = runBlockedReason(job, localRunStatus[job.id]);
    if (blockedReason) {
      setError(blockedReason);
      return;
    }
    runLockRef.current = true;
    const input: CronPreviewInput = { action: "run", kind: "agent_turn", id: job.id, revision: job.revision };
    setError("");
    setBusy(`run:${job.id}`);
    try {
      const response = await previewMutation.mutateAsync(input);
      const revision = previewRevision(response);
      if (job.revision && revision !== job.revision) {
        throw new ApiError(409, "stale_revision");
      }
      setConfirmError("");
      setPending({
        action: "run",
        taskName: job.name,
        id: job.id,
        response,
        revision,
        title: "确认试跑任务",
        summary: `试跑任务：${job.name}（${job.id}）`,
        confirmLabel: "确认试跑",
        tone: "primary",
        warning:
          "试跑会真实执行引擎/工具并投递结果，once 任务成功后会被停用；返回“试跑已发起”不代表已送达。部分成功时禁止整轮重跑，结果不确定时不会自动重发。",
      });
    } catch (cause) {
      runLockRef.current = false;
      const message = cronErrorMessage(cause);
      setError(message);
      toast(message, "error");
    } finally {
      setBusy("");
    }
  }

  async function beginDelete(kind: CronKind, id: string, taskName: string, expectedRevision: string) {
    const input: CronPreviewInput = { action: "delete", kind, id, revision: expectedRevision };
    setError("");
    setBusy(`delete:${id}`);
    try {
      const response = await previewMutation.mutateAsync(input);
      const revision = previewRevision(response);
      if (expectedRevision && revision !== expectedRevision) {
        throw new ApiError(409, "stale_revision");
      }
      setConfirmError("");
      setPending({
        action: "delete",
        taskName,
        id,
        kind,
        response,
        revision,
        title: "确认删除任务",
        summary: `删除任务：${taskName}（${id}）`,
        confirmLabel: "确认删除",
        tone: "danger",
        warning: "删除后不可恢复，正在运行的任务不受影响。",
      });
    } catch (cause) {
      const message = cronErrorMessage(cause);
      setError(message);
      toast(message, "error");
    } finally {
      setBusy("");
    }
  }

  function buildConfirmInput(current: PendingConfirm): CronConfirmInput {
    const common = {
      confirm_token: current.response.confirm_token,
      confirm_nonce: current.response.confirm_nonce,
      revision: current.revision,
    };
    if (current.action === "save") {
      return { action: "save", payload: current.payload!, ...common };
    }
    if (current.action === "toggle") {
      return {
        action: "toggle",
        kind: "agent_turn",
        id: current.id!,
        enabled: current.enabled!,
        ...common,
      };
    }
    if (current.action === "run") {
      return { action: "run", id: current.id!, ...common };
    }
    return { action: "delete", kind: current.kind!, id: current.id!, ...common };
  }

  async function confirmPending() {
    if (!pending || confirmLockRef.current) return;
    const currentKind = pending.kind ?? pending.payload?.kind
      ?? (pending.action === "toggle" || pending.action === "run" ? "agent_turn" : undefined);
    const currentId = pending.id ?? pending.payload?.id ?? "";
    if (currentKind && currentId) {
      const metadata = currentKind === "agent_turn"
        ? data.jobs.find((job) => job.id === currentId)
        : data.reminders.find((reminder) => String(reminder.id) === currentId);
      if (!metadata || metadata.revision !== pending.revision) {
        setConfirmError("任务版本已变化，本次确认已阻止；请取消并基于最新详情重新发起。");
        return;
      }
    }
    if (pending.action === "run") {
      const latestJob = data.jobs.find((job) => job.id === pending.id);
      if (!latestJob) {
        setConfirmError("任务已不存在，请取消并刷新任务列表。");
        return;
      }
      const blockedReason = runBlockedReason(latestJob, localRunStatus[pending.id!]);
      if (blockedReason) {
        setConfirmError(blockedReason);
        return;
      }
    }
    confirmLockRef.current = true;
    setBusy("confirm");
    setConfirmError("");
    try {
      const result = await confirmMutation.mutateAsync(buildConfirmInput(pending));
      if (pending.action === "save") {
        const savedId = result.save?.id ?? pending.payload?.id ?? "";
        setPending(null);
        setEditor(null);
        setFormError("");
        toast(`已保存：${savedId}`, "success");
        return;
      }
      if (pending.action === "toggle") {
        toast(`${pending.enabled ? "已启用：" : "已停用："}${pending.id}`, "success");
        setPending(null);
        return;
      }
      if (pending.action === "delete") {
        toast(`已删除：${pending.id}`, "success");
        setPending(null);
        return;
      }
      const message = result.run?.message || `试跑已发起：${pending.id}`;
      markLocalRun(pending.id!, "running");
      runLockRef.current = false;
      setPending(null);
      setNotice({
        tone: "info",
        title: "试跑已发起（不代表已送达）",
        message: `${message}。任务会真实执行并投递，请稍后刷新核对 last_status；结果不确定时系统不会自动重发。`,
      });
      toast(message, "info");
    } catch (cause) {
      if (isStaleRevisionError(cause)) {
        if (pending.action === "run") runLockRef.current = false;
        setPending(null);
        if (pending.action === "save") setEditor(null);
        setError(cronErrorMessage(cause));
        toast(cronErrorMessage(cause), "error");
        void query.refetch();
        return;
      }
      if (pending.action === "run" && isJobRunningError(cause)) {
        markLocalRun(pending.id!, "running");
        runLockRef.current = false;
        setPending(null);
        setError(cronErrorMessage(cause));
        toast(cronErrorMessage(cause), "error");
        return;
      }
      if (pending.action === "run" && isUncertainError(cause)) {
        markLocalRun(pending.id!, "uncertain");
        runLockRef.current = false;
        setPending(null);
        setNotice({
          tone: "warning",
          title: "试跑结果不确定",
          message:
            "请求可能已在服务端发起并投递，当前无法确认是否送达或部分送达。已停止自动重发；请刷新并核对投递记录与任务状态，再决定是否操作。",
        });
        toast("试跑结果不确定，请刷新核对，不会自动重发。", "error");
        return;
      }
      setConfirmError(cronErrorMessage(cause));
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

  if (query.isPending && !query.data) return <LoadingPanel label="正在读取定时任务…" />;
  if (!query.data && query.isError) {
    return (
      <ErrorPanel
        title="定时任务读取失败"
        message={cronListErrorMessage(query.error)}
        onRetry={() => void query.refetch()}
      />
    );
  }
  if (!query.data) {
    return (
      <EmptyPanel
        title="暂无定时任务数据"
        description="服务端尚未返回任务列表，请稍后刷新。"
      />
    );
  }

  const data = query.data;
  const jobs = data.jobs ?? [];
  const reminders = data.reminders ?? [];
  const errors = data.errors ?? [];
  const total = jobs.length + reminders.length;

  function openCreate() {
    setFormError("");
    setError("");
    setEditor({ key: "create", mode: "create", initial: createCronFormState(data) });
  }

  async function openEditJob(job: CronJobMetadata) {
    if (detailLockRef.current) return;
    detailLockRef.current = true;
    setFormError("");
    setError("");
    setBusy(`detail:${job.id}`);
    try {
      const detail = await getCronDetail("agent_turn", job.id);
      if (detail.kind !== "agent_turn") throw new Error("详情类型不匹配");
      setEditor({
        key: `edit-job-${job.id}`,
        mode: "edit",
        initial: editCronJobState(detail),
      });
    } catch (cause) {
      setError(cronErrorMessage(cause));
      toast(cronErrorMessage(cause), "error");
    } finally {
      detailLockRef.current = false;
      setBusy("");
    }
  }

  async function openEditReminder(reminder: CronReminderMetadata) {
    const id = String(reminder.id);
    if (detailLockRef.current) return;
    detailLockRef.current = true;
    setFormError("");
    setError("");
    setBusy(`detail:${id}`);
    try {
      const detail = await getCronDetail("reminder", id);
      if (detail.kind !== "reminder") throw new Error("详情类型不匹配");
      setEditor({
        key: `edit-reminder-${id}`,
        mode: "edit",
        initial: editReminderState(detail),
      });
    } catch (cause) {
      setError(cronErrorMessage(cause));
      toast(cronErrorMessage(cause), "error");
    } finally {
      detailLockRef.current = false;
      setBusy("");
    }
  }

  const preview = pending?.response.preview;

  return (
    <div className={styles.page}>
      <PageHeader
        code="07"
        title="定时任务"
        description="管理自主任务与固定提醒；保存、启停、试跑、删除均走两段确认并留审计。"
        actions={
          <>
            <Button
              type="button"
              variant="secondary"
              onClick={() => void refreshCron()}
              disabled={query.isFetching}
            >
              {query.isFetching ? <Spinner label="正在刷新" /> : null}
              刷新任务
            </Button>
            <Button type="button" variant="primary" onClick={openCreate} disabled={Boolean(busy)}>
              新建任务
            </Button>
          </>
        }
      />

      {query.isError ? (
        <Alert tone="warning" title="自动刷新失败">
          当前显示上次成功读取的数据；正在编辑的草稿不会被清除，请稍后重试或点击「刷新任务」。
        </Alert>
      ) : null}
      {errors.length ? (
        <Alert tone="warning" title="部分任务配置读取不完整">
          {errors.join("；")}
        </Alert>
      ) : null}
      {error ? <Alert tone="danger" title="操作未完成">{error}</Alert> : null}
      {notice ? (
        <Alert tone={notice.tone} title={notice.title}>
          {notice.message}
        </Alert>
      ) : null}
      <Alert tone="info" title="计划副作用与投递结果">
        任务保存本身不会发送消息；启用后到点自动执行/投递。试跑会真实执行并投递，返回“已发起”不代表已送达；部分成功时禁止整轮重跑，结果不确定时不会自动重发。
      </Alert>
      <Alert tone="info" title="时间口径">
        时间按任务/预览返回的 tz 展示；新建任务默认时区来自后端 {data.default_tz || CRON_DEFAULT_TIME_ZONE}（API 未返回时回退浏览器本地时区）。
      </Alert>

      {total === 0 ? (
        <EmptyPanel
          title="还没有定时任务"
          description="新建自主任务或提醒后，到点会按调度自动执行并投递。你可以在右上角创建第一条任务。"
        >
          <Button type="button" variant="primary" onClick={openCreate}>
            新建任务
          </Button>
        </EmptyPanel>
      ) : null}

      <section className={styles.section} aria-labelledby="cron-jobs-heading">
        <div className={styles.sectionHeading}>
          <div>
            <span className="mono">CRON / JOBS</span>
            <h2 id="cron-jobs-heading">自主任务</h2>
            <p>{jobs.length} 条 · 到点执行引擎/工具并把结果投递到目标。</p>
          </div>
        </div>
        {jobs.length === 0 ? (
          <EmptyPanel
            title="暂无自主任务"
            description="新建自主任务后，到点会执行一轮对话并投递结果。"
          />
        ) : (
          <div className={styles.jobList}>
            {jobs.map((job) => {
              const status = jobRunStatus(job);
              const blockedReason = runBlockedReason(job, localRunStatus[job.id]);
              const targets = jobTargets(job);
              const targetResults = lastRunTargets(job);
              return (
                <article key={job.id} className={styles.card} aria-label={`自主任务 ${job.name}`}>
                  <div className={styles.cardMain}>
                    <div className={styles.titleRow}>
                      <span className={`${styles.badge} ${job.enabled ? styles.badgeActive : ""}`}>
                        {job.enabled ? "启用" : "停用"}
                      </span>
                      <h3>{job.name}</h3>
                      <code>{job.id}</code>
                      {job.delete_after_run ? <span className={styles.badge}>一次性</span> : null}
                      {job.trusted ? <span className={`${styles.badge} ${styles.badgeTrusted}`}>TRUSTED</span> : null}
                    </div>
                    <dl className={styles.facts}>
                      <div><dt>调度</dt><dd className="mono">{job.cron || "—"}</dd></div>
                      <div><dt>推送目标</dt><dd>{targets.length ? targets.join("、") : "—"}</dd></div>
                      <div><dt>时区</dt><dd>{cronTimeZoneLabel(job.tz)}</dd></div>
                      <div><dt>下次运行</dt><dd>{formatCronTimestamp(job.next_run_at_ms, job.tz)}</dd></div>
                      <div>
                        <dt>上次运行</dt>
                        <dd>
                          {formatCronTimestamp(job.last_run_at_ms, job.tz)}
                          {status ? ` · ${lastStatusLabel(status)}` : ""}
                        </dd>
                      </div>
                    </dl>
                    {targetResults.length ? (
                      <div className={styles.targetResults}>
                        <span>上次逐目标投递摘要（已脱敏）</span>
                        <ul aria-label="上次逐目标投递摘要">
                          {targetResults.map((result, index) => {
                            const error = targetErrorLabel(result.errorType);
                            return (
                              <li key={`${result.target}-${index}`}>
                                <span>目标 {index + 1}</span>
                                <code>{redactTarget(result.target)}</code>
                                <span>{targetStatusLabel(result.status)}</span>
                                {error ? <small>{error}</small> : null}
                              </li>
                            );
                          })}
                        </ul>
                      </div>
                    ) : null}
                    <p className={styles.message}>
                      {typeof job.message_len === "number" ? `正文 ${job.message_len} 字（编辑时加载详情）` : "正文未随列表返回"}
                    </p>
                    {blockedReason ? (
                      <Alert tone="warning" title="试跑已禁用">
                        {blockedReason}
                      </Alert>
                    ) : null}
                  </div>
                  <div className={styles.actions}>
                    <Button
                      type="button"
                      variant="secondary"
                      onClick={() => void openEditJob(job)}
                      disabled={Boolean(busy)}
                      aria-label={`编辑 ${job.name}`}
                    >
                      编辑
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      onClick={() => void beginToggle(job, !job.enabled)}
                      disabled={Boolean(busy)}
                      aria-label={`${job.enabled ? "停用" : "启用"} ${job.name}`}
                    >
                      停用/启用
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      onClick={() => void beginRun(job)}
                      disabled={Boolean(busy) || pending?.action === "run" || Boolean(blockedReason)}
                      aria-label={`试跑 ${job.name}`}
                    >
                      试跑
                    </Button>
                    <Button
                      type="button"
                      variant="danger"
                      onClick={() => void beginDelete("agent_turn", job.id, job.name, job.revision)}
                      disabled={Boolean(busy)}
                      aria-label={`删除 ${job.name}`}
                    >
                      删除
                    </Button>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </section>

      <section className={styles.section} aria-labelledby="cron-reminders-heading">
        <div className={styles.sectionHeading}>
          <div>
            <span className="mono">CRON / REMINDERS</span>
            <h2 id="cron-reminders-heading">提醒</h2>
            <p>{reminders.length} 条 · 固定文本提醒，不走 LLM。</p>
          </div>
        </div>
        {reminders.length === 0 ? (
          <EmptyPanel title="暂无提醒" description="新建提醒后，到点会投递固定文本。" />
        ) : (
          <div className={styles.jobList}>
            {reminders.map((reminder) => {
              const id = String(reminder.id);
              const once = reminder.kind !== "cron";
              return (
                <article key={id} className={styles.card} aria-label={`提醒 ${id}`}>
                  <div className={styles.cardMain}>
                    <div className={styles.titleRow}>
                      <span className={`${styles.badge} ${styles.badgeActive}`}>启用</span>
                      <h3>提醒 #{id}</h3>
                      <code className="mono">{id}</code>
                      <span className={styles.badge}>{once ? "一次性" : "周期"}</span>
                    </div>
                    <dl className={styles.facts}>
                      <div><dt>调度</dt><dd className="mono">{once ? "一次性" : reminder.cron || "—"}</dd></div>
                      <div><dt>推送目标</dt><dd>{reminder.target || "—"}</dd></div>
                      <div><dt>下次发送</dt><dd>{formatCronSeconds(reminder.next_run, reminder.tz)}</dd></div>
                      <div><dt>时区</dt><dd>{cronTimeZoneLabel(reminder.tz)}</dd></div>
                    </dl>
                    <p className={styles.message}>固定文本正文仅在编辑详情中加载。</p>
                  </div>
                  <div className={styles.actions}>
                    <Button
                      type="button"
                      variant="secondary"
                      onClick={() => void openEditReminder(reminder)}
                      disabled={Boolean(busy)}
                      aria-label={`编辑提醒 ${id}`}
                    >
                      编辑
                    </Button>
                    <Button
                      type="button"
                      variant="danger"
                      onClick={() => void beginDelete("reminder", id, `提醒 #${id}`, reminder.revision)}
                      disabled={Boolean(busy)}
                      aria-label={`删除提醒 ${id}`}
                    >
                      删除
                    </Button>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </section>

      {editor ? (
        <CronForm
          key={editor.key}
          data={data}
          editor={editor}
          busy={busy === "save-preview" || busy === "confirm"}
          error={formError}
          onClose={() => {
            setEditor(null);
            setFormError("");
          }}
          onSubmit={(payload) => void beginSave(payload)}
        />
      ) : null}

      <ConfirmDialog
        open={pending !== null}
        title={pending?.title ?? "确认操作"}
        summary={pending?.summary ?? ""}
        confirmLabel={pending?.confirmLabel ?? "确认执行"}
        tone={pending?.tone ?? "primary"}
        busy={busy === "confirm"}
        error={confirmError}
        warning={pending?.warning ?? ""}
        onCancel={cancelPending}
        onConfirm={() => void confirmPending()}
      >
        {pending && preview ? (
          <>
            {pending.action === "save" ? (
              <dl className={styles.preview}>
                <div><dt>名称</dt><dd>{preview.name}</dd></div>
                <div><dt>类型</dt><dd>{preview.kind === "reminder" ? "提醒" : "自主任务"}</dd></div>
                <div><dt>版本</dt><dd className="mono">{pending.revision || "新任务"}</dd></div>
                <div><dt>调度摘要</dt><dd>{preview.summary || "—"}</dd></div>
                <div><dt>cron</dt><dd className="mono">{preview.cron || "—"}</dd></div>
                <div><dt>下次运行</dt><dd>{preview.next_run_text ? `${preview.next_run_text}（${preview.tz || pending.payload?.tz || data.default_tz || CRON_DEFAULT_TIME_ZONE}）` : "—"}</dd></div>
                <div><dt>目标</dt><dd>{preview.target || "—"}</dd></div>
                {pending.payload?.targets && pending.payload.targets.length > 1 ? (
                  <div><dt>全部目标</dt><dd>{pending.payload.targets.join("、")}</dd></div>
                ) : null}
                <div><dt>trusted</dt><dd>{preview.trusted ? "是（超管权限）" : "否"}</dd></div>
                <div><dt>保存状态</dt><dd>{preview.enabled ? "启用" : "停用"}</dd></div>
                <div>
                  <dt>一次性</dt>
                  <dd>{preview.delete_after_run ? "是（跑完自动停用）" : "否"}</dd>
                </div>
              </dl>
            ) : (
              <dl className={styles.preview}>
                <div><dt>任务</dt><dd>{pending.taskName}</dd></div>
                <div><dt>任务 ID</dt><dd className="mono">{pending.id ?? preview.name}</dd></div>
                <div><dt>版本</dt><dd className="mono">{pending.revision || "—"}</dd></div>
                <div><dt>操作</dt><dd>{preview.summary || pending.action}</dd></div>
                {pending.action === "toggle" ? (
                  <div><dt>目标状态</dt><dd>{pending.enabled ? "启用" : "停用"}</dd></div>
                ) : null}
              </dl>
            )}
            <p className={styles.expiry}>
              确认凭证 {pending.response.expires_in} 秒内有效；过期或已使用后需要重新发起。
            </p>
          </>
        ) : null}
      </ConfirmDialog>
    </div>
  );
}
