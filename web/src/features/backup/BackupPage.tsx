import { useEffect, useRef, useState } from "react";
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { Drawer } from "../../components/Drawer";
import { Modal } from "../../components/Modal";
import { PageHeader } from "../../components/PageHeader";
import { Spinner } from "../../components/Spinner";
import { EmptyPanel, ErrorPanel, LoadingPanel } from "../../components/StateViews";
import { useToast } from "../../components/Toast";
import { ApiError } from "../../lib/api/client";
import { backupErrorMessage, startBackupDownload, withBackupDownloadLock } from "./api";
import { backupItemIdentity } from "./identity";
import {
  useBackupQuery,
  useDeleteBackupMutation,
  useDownloadBackupMutation,
  useRunBackupMutation,
  useVerifyBackupMutation,
} from "./queries";
import type {
  BackupChecksumStatus,
  BackupDeleteConfirmation,
  BackupDownloadConfirmation,
  BackupItem,
  BackupRunConfirmation,
  BackupVerifyResult,
  BackupVerifyStatus,
} from "./types";
import styles from "./BackupPage.module.css";

type ConfirmationState =
  | { kind: "run"; challenge: BackupRunConfirmation; identity: string }
  | { kind: "delete"; item: BackupItem; challenge: BackupDeleteConfirmation; identity: string }
  | { kind: "download"; item: BackupItem; challenge: BackupDownloadConfirmation; identity: string };

interface VerificationEntry {
  identity: string;
  result: BackupVerifyResult;
}

const numberFormatter = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 0 });
const dateTimeFormatter = new Intl.DateTimeFormat("zh-CN", {
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
});

function formatNumber(value: number | null | undefined) {
  return typeof value === "number" && Number.isFinite(value)
    ? numberFormatter.format(value)
    : "—";
}

function formatBytes(value: number | null | undefined) {
  if (typeof value !== "number" || !Number.isFinite(value) || value < 0) return "—";
  if (value === 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const exponent = Math.max(0, Math.min(Math.floor(Math.log(value) / Math.log(1024)), units.length - 1));
  const scaled = value / 1024 ** exponent;
  return `${scaled >= 10 || exponent === 0 ? scaled.toFixed(0) : scaled.toFixed(1)} ${units[exponent]}`;
}

function formatTimestamp(seconds: number | null | undefined) {
  if (typeof seconds !== "number" || !Number.isFinite(seconds) || seconds <= 0) return "—";
  const date = new Date(seconds * 1_000);
  return Number.isNaN(date.getTime()) ? "—" : dateTimeFormatter.format(date);
}

function formatAge(hours: number | null | undefined) {
  if (typeof hours !== "number" || !Number.isFinite(hours) || hours < 0) return "—";
  if (hours < 1) return "不足1小时";
  if (hours < 48) return `${Math.round(hours)} 小时`;
  return `${Math.round(hours / 24)} 天`;
}

function isLatest(item: BackupItem, latest: BackupItem | null) {
  return latest?.name === item.name;
}

function secondStageErrorMessage(error: unknown) {
  if (error instanceof ApiError && error.status >= 400 && error.status < 500) {
    return `${backupErrorMessage(error)} 未自动重试。`;
  }
  return "操作结果不确定，未自动重试。请刷新备份状态后再决定。";
}

function runTargetIdentity(data: { dir: string; keep: number; mirror_dir: string }): string {
  return JSON.stringify([data.dir, data.keep, data.mirror_dir]);
}

function challengeMatchesItem(
  challenge: { name: string; bytes: number; mtime: number },
  item: BackupItem,
): boolean {
  return challenge.name === item.name && challenge.bytes === item.bytes && challenge.mtime === item.mtime;
}

const verifyStatusCopy: Record<BackupVerifyStatus, string> = {
  ok: "结构校验通过",
  corrupt: "归档已损坏",
  unreadable: "归档不可读",
};

const checksumStatusCopy: Record<BackupChecksumStatus, string> = {
  verified: "SHA-256 一致（已比对 sidecar）",
  missing: "未找到 .sha256 sidecar，未做摘要比对",
  mismatch: "SHA-256 不一致（文件可能被篡改或写入中断）",
  unreadable: "校验文件或归档不可读，未完成 SHA-256 比对",
};

function verifyAlertCopy(result: BackupVerifyResult) {
  if (!result.ok) {
    return { tone: "danger" as const, title: "校验失败" };
  }
  if (result.checksum === "verified") {
    return { tone: "success" as const, title: "校验通过" };
  }
  return { tone: "warning" as const, title: "校验通过（未比对 SHA-256）" };
}

function confirmationCopy(confirmation: ConfirmationState) {
  switch (confirmation.kind) {
    case "run":
      return {
        title: "确认启动备份",
        summary: "将启动一次手动备份。请核对目标目录、保留数量与镜像配置。",
        confirmLabel: "确认启动备份",
        tone: "primary" as const,
        warning: "备份是异步任务，启动成功不代表备份完成；页面会在任务运行期间加快状态读取。",
      };
    case "delete":
      return {
        title: "确认永久删除备份",
        summary: `将永久删除 ${confirmation.challenge.name} 及其 .sha256 校验文件。`,
        confirmLabel: "永久删除此备份",
        tone: "danger" as const,
        warning: "删除不可撤销。最新一份归档由后端保护；删除前请确认该归档不再需要。",
      };
    case "download":
      return {
        title: "确认下载备份",
        summary: `将签发一次性下载票据并下载 ${confirmation.challenge.name}。`,
        confirmLabel: "确认并下载",
        tone: "danger" as const,
        warning: "备份可能包含聊天记录、知识库和人格等敏感数据，请保存到受控位置。下载票据 90 秒内有效、一次性且绑定来源 IP；页面不会显示、保存或记录票据。支持 Web Locks 的浏览器会跨标签页排队；请勿并行下载。",
      };
  }
}

export function BackupPage() {
  const query = useBackupQuery();
  const runMutation = useRunBackupMutation();
  const deleteMutation = useDeleteBackupMutation();
  const downloadMutation = useDownloadBackupMutation();
  const verifyMutation = useVerifyBackupMutation();
  const { toast } = useToast();
  const [confirmation, setConfirmation] = useState<ConfirmationState | null>(null);
  const [cleanupOpen, setCleanupOpen] = useState(false);
  const [restoreOpen, setRestoreOpen] = useState(false);
  const [restoreAcknowledged, setRestoreAcknowledged] = useState(false);
  const [verification, setVerification] = useState<Record<string, VerificationEntry>>({});
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const requestController = useRef<AbortController | null>(null);
  const requestActive = useRef(false);
  const data = query.data;
  const dataRef = useRef(data);
  const isBusy = busy !== "";
  const isConfirming = busy.endsWith("-confirm");
  const actionsDisabled = isBusy || confirmation !== null;

  useEffect(() => {
    dataRef.current = data;
  }, [data]);

  useEffect(() => {
    return () => {
      requestController.current?.abort();
      requestActive.current = false;
    };
  }, []);

  function beginRequest() {
    if (requestActive.current) return null;
    const controller = new AbortController();
    requestController.current = controller;
    requestActive.current = true;
    return controller.signal;
  }

  function endRequest() {
    requestActive.current = false;
    requestController.current = null;
  }

  function showFirstStageError(cause: unknown, signal: AbortSignal) {
    if (signal.aborted) return;
    const message = backupErrorMessage(cause);
    setError(message);
    toast(message, "error");
  }

  async function startRun() {
    if (!data?.write_enabled || data.job.running || actionsDisabled) return;
    const signal = beginRequest();
    if (!signal) return;
    setBusy("run");
    setError("");
    try {
      const result = await runMutation.mutateAsync({ signal });
      if (!("need_confirm" in result)) {
        throw new Error("备份启动未返回确认信息，请刷新后重试。");
      }
      if (result.dir !== data.dir || result.keep !== data.keep || result.mirror_dir !== data.mirror_dir) {
        throw new Error("备份目标在确认前已变化，请刷新后重新发起。");
      }
      setConfirmation({ kind: "run", challenge: result, identity: runTargetIdentity(data) });
    } catch (cause) {
      showFirstStageError(cause, signal);
    } finally {
      setBusy("");
      endRequest();
    }
  }

  async function startDelete(item: BackupItem) {
    if (!data?.write_enabled || isLatest(item, data.latest) || actionsDisabled) return;
    const signal = beginRequest();
    if (!signal) return;
    setBusy(`delete:${item.name}`);
    setError("");
    try {
      const result = await deleteMutation.mutateAsync({ name: item.name, signal });
      if (!("need_confirm" in result)) {
        throw new Error("删除操作未返回确认信息，请刷新后重试。");
      }
      if (!challengeMatchesItem(result, item)) {
        throw new Error("后端确认目标与当前归档不一致，请刷新后重新发起。");
      }
      setConfirmation({ kind: "delete", item, challenge: result, identity: backupItemIdentity(item) });
    } catch (cause) {
      showFirstStageError(cause, signal);
    } finally {
      setBusy("");
      endRequest();
    }
  }

  async function startDownload(item: BackupItem) {
    if (actionsDisabled) return;
    const signal = beginRequest();
    if (!signal) return;
    setBusy(`download:${item.name}`);
    setError("");
    try {
      const result = await downloadMutation.mutateAsync({ name: item.name, signal });
      if (!("need_confirm" in result)) {
        throw new Error("下载操作未返回确认信息，请刷新后重试。");
      }
      if (!challengeMatchesItem(result, item)) {
        throw new Error("后端确认目标与当前归档不一致，请刷新后重新发起。");
      }
      setConfirmation({ kind: "download", item, challenge: result, identity: backupItemIdentity(item) });
    } catch (cause) {
      showFirstStageError(cause, signal);
    } finally {
      setBusy("");
      endRequest();
    }
  }

  async function verifyItem(item: BackupItem) {
    if (actionsDisabled) return;
    const signal = beginRequest();
    if (!signal) return;
    setBusy(`verify:${item.name}`);
    setError("");
    try {
      const result = await verifyMutation.mutateAsync({ name: item.name, signal });
      setVerification((current) => ({
        ...current,
        [item.name]: { identity: backupItemIdentity(item), result },
      }));
      if (result.ok) toast(`归档 ${item.name} 校验通过`, "success");
      else toast(`归档 ${item.name} 校验失败`, "error");
    } catch (cause) {
      showFirstStageError(cause, signal);
    } finally {
      setBusy("");
      endRequest();
    }
  }

  function confirmationTargetCurrent(
    current: ConfirmationState,
    snapshot: typeof data = dataRef.current,
  ): boolean {
    if (!snapshot) return false;
    if (current.kind === "run") return runTargetIdentity(snapshot) === current.identity;
    const item = snapshot.items?.find((candidate) => candidate.name === current.item.name);
    return Boolean(
      item &&
      backupItemIdentity(item) === current.identity &&
      challengeMatchesItem(current.challenge, item),
    );
  }

  function rejectChangedTarget() {
    const message = confirmation?.kind === "run"
      ? "备份目标在确认期间已变化，未执行。请刷新后重新发起。"
      : "归档在确认期间已变化，未执行。请刷新后重新发起。";
    setConfirmation(null);
    setError(message);
    toast(message, "error");
  }

  async function confirmAction() {
    const current = confirmation;
    if (!current || isBusy) return;
    if (!confirmationTargetCurrent(current)) {
      rejectChangedTarget();
      return;
    }
    const signal = beginRequest();
    if (!signal) return;
    setBusy(`${current.kind}-confirm`);
    setError("");

    try {
      if (current.kind === "run") {
        const result = await runMutation.mutateAsync({ confirm: current.challenge, signal });
        if (!("ok" in result)) throw new Error("备份启动确认结果异常，请刷新后重试。");
        setConfirmation(null);
        toast("备份任务已启动，请等待状态更新。", "success");
        void query.refetch();
        return;
      }

      if (current.kind === "delete") {
        const result = await deleteMutation.mutateAsync({
          name: current.item.name,
          confirm: current.challenge,
          signal,
        });
        if (!("ok" in result)) throw new Error("删除确认结果异常，请刷新后重试。");
        setConfirmation(null);
        setVerification((currentState) => {
          const next = { ...currentState };
          delete next[current.item.name];
          return next;
        });
        toast(`归档 ${current.item.name} 已删除`, "success");
        void query.refetch();
        return;
      }

      let started = false;
      let targetChanged = false;
      let downloadFailure: unknown = null;
      await withBackupDownloadLock(async () => {
        if (!confirmationTargetCurrent(current)) {
          targetChanged = true;
          return;
        }
        const result = await downloadMutation.mutateAsync({
          name: current.item.name,
          confirm: current.challenge,
          signal,
        });
        if (!("ok" in result) || result.name !== current.item.name) {
          throw new Error("下载确认结果异常，请重新发起下载。");
        }
        try {
          await startBackupDownload(result.download_url, {
            fileName: current.item.name,
            signal,
          });
          started = true;
        } catch (cause) {
          downloadFailure = cause;
        }
      }, signal);
      if (targetChanged) {
        rejectChangedTarget();
        return;
      }
      if (!started) {
        if (signal.aborted) return;
        setConfirmation(null);
        const message = downloadFailure instanceof ApiError
          ? `下载未完成：${backupErrorMessage(downloadFailure)} 下载票据已使用，请重新发起下载。`
          : "下载未完成，未自动重试。请重新发起下载以获取新票据。";
        setError(message);
        toast(message, "error");
        return;
      }
      setConfirmation(null);
      toast("下载已发起；一次性票据未被保存。", "success");
    } catch (cause) {
      setConfirmation(null);
      if (!signal.aborted) {
        const message = secondStageErrorMessage(cause);
        setError(message);
        toast(message, "error");
        if (current.kind !== "download") void query.refetch();
      }
    } finally {
      setBusy("");
      endRequest();
    }
  }

  function openRestoreRisk() {
    if (actionsDisabled) return;
    setRestoreAcknowledged(false);
    setRestoreOpen(true);
  }

  function acknowledgeRestoreRisk() {
    if (!restoreAcknowledged) return;
    setRestoreOpen(false);
    toast("已确认恢复风险；Web 不会执行恢复。", "info");
  }

  const header = (
    <PageHeader
      code="11"
      title="备份与恢复"
      description="管理归档、校验与清理；恢复只能由授权人员按 SSH/CLI 运行手册执行。"
      actions={
        <div className={styles.headerActions}>
          <span className={styles.sync}>
            {data ? `更新于 ${formatTimestamp(data.generated_at)}` : "等待首次读取"}
          </span>
          <Button
            type="button"
            variant="secondary"
            onClick={() => void query.refetch()}
            disabled={query.isFetching || isBusy}
          >
            {query.isFetching ? "读取中…" : "刷新状态"}
          </Button>
          <Button
            type="button"
            variant="primary"
            onClick={() => void startRun()}
            disabled={!data?.write_enabled || data.job.running || actionsDisabled}
          >
            {busy === "run" ? <Spinner label="正在发起备份" /> : null}
            {data?.job.running ? "备份任务运行中" : "立即备份"}
          </Button>
        </div>
      }
    />
  );

  if (!data) {
    return (
      <div className={styles.page} data-testid="backup-page">
        {header}
        {query.isError ? (
          <ErrorPanel
            title="备份状态读取失败"
            message={backupErrorMessage(query.error)}
            onRetry={() => void query.refetch()}
          />
        ) : (
          <LoadingPanel label="正在读取备份状态" />
        )}
      </div>
    );
  }

  const items = data.items ?? [];
  const cleanupItems = items.filter((item) => !isLatest(item, data.latest));
  const latestStale = data.latest !== null && data.latest.age_h > 30;
  const diskPercent = data.disk && data.disk.total > 0
    ? Math.min(100, Math.max(0, (data.disk.used / data.disk.total) * 100))
    : null;
  const copy = confirmation ? confirmationCopy(confirmation) : null;

  return (
    <div className={styles.page} data-testid="backup-page">
      {header}

      {query.isError ? (
        <Alert tone="danger" title="自动刷新失败">
          当前显示上次成功读取的数据。{backupErrorMessage(query.error)}
        </Alert>
      ) : null}
      {data.errors.length ? (
        <Alert tone="warning" title={`部分备份状态不可用 · ${data.errors.length} 项`}>
          <ul className={styles.errorList}>
            {data.errors.map((item, index) => <li key={`${item}-${index}`}>{item}</li>)}
          </ul>
        </Alert>
      ) : null}
      {!data.write_enabled ? (
        <Alert tone="warning" title="写面当前关闭">
          可以查看、校验和下载归档；启动备份与清理归档需要先启用 Web 写面。
        </Alert>
      ) : null}
      {!data.enabled ? (
        <Alert tone="warning" title="自动备份未启用">
          自动备份当前关闭。手动备份是否可执行仍取决于 Web 写面和后端配置。
        </Alert>
      ) : null}
      {data.job.running ? (
        <Alert tone="info" title="备份任务正在运行">
          开始于 {formatTimestamp(data.job.started_at)}。运行期间会每 5 秒读取一次状态，完成后恢复常规轮询。
        </Alert>
      ) : null}
      {data.job.last_error ? (
        <Alert tone="danger" title="最近一次备份失败">{data.job.last_error}</Alert>
      ) : null}
      {data.mirror.configured && !data.mirror.readable ? (
        <Alert tone="warning" title="镜像目录不可读">
          镜像归档状态可能不完整，请检查后端配置或目录权限。
        </Alert>
      ) : null}
      {latestStale ? (
        <Alert tone="warning" title="最新归档已超过 30 小时">
          最新归档为 {data.latest ? formatAge(data.latest.age_h) : "—"}前创建，请检查自动备份是否正常。
        </Alert>
      ) : null}
      {error ? <Alert tone="danger" title="操作未完成">{error}</Alert> : null}

      <section className={styles.section} aria-labelledby="backup-summary-title">
        <div className={styles.sectionHeading}>
          <div>
            <span className="mono">BACKUP / STATUS</span>
            <h2 id="backup-summary-title">备份摘要</h2>
            <p>归档、任务与磁盘状态来自同一份快照；部分字段失败不会隐藏健康数据。</p>
          </div>
        </div>
        <dl className={styles.summaryGrid} aria-label="备份摘要">
          <div className={styles.summaryCard}>
            <dt>归档数量</dt>
            <dd>
              <strong className={styles.summaryValue}>{formatNumber(data.totals?.count)}</strong>
              <small>合计 {formatBytes(data.totals?.bytes)}</small>
            </dd>
          </div>
          <div className={styles.summaryCard}>
            <dt>备份任务</dt>
            <dd>
              <strong className={styles.summaryValue}>{data.job.running ? "运行中" : "空闲"}</strong>
              <small>
                {data.job.last
                  ? `最近 ${data.job.last.strategy || "未标注"} · ${formatBytes(data.job.last.bytes)}`
                  : "暂无已完成任务"}
              </small>
            </dd>
          </div>
          <div className={styles.summaryCard}>
            <dt>最新归档</dt>
            <dd>
              <strong className={styles.summaryValue}>{data.latest ? formatAge(data.latest.age_h) : "—"}</strong>
              <small>{data.latest ? formatTimestamp(data.latest.mtime) : "暂无归档"}</small>
            </dd>
          </div>
          <div className={styles.summaryCard}>
            <dt>磁盘可用</dt>
            <dd>
              <strong className={styles.summaryValue}>{formatBytes(data.disk?.free)}</strong>
              {diskPercent !== null ? (
                <>
                  <div
                    className={styles.progress}
                    role="progressbar"
                    aria-label="备份磁盘使用率"
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-valuenow={Math.round(diskPercent)}
                    aria-valuetext={`已用 ${formatBytes(data.disk?.used)}，共 ${formatBytes(data.disk?.total)}`}
                  >
                    <span style={{ width: `${diskPercent}%` }} />
                  </div>
                  <small>已用 {formatBytes(data.disk?.used)} / {formatBytes(data.disk?.total)}</small>
                </>
              ) : <small>磁盘状态暂不可用</small>}
            </dd>
          </div>
        </dl>
      </section>

      <section className={styles.section} aria-labelledby="backup-archives-title">
        <div className={styles.sectionHeading}>
          <div>
            <span className="mono">ARCHIVE / INDEX</span>
            <h2 id="backup-archives-title">备份归档</h2>
            <p>校验按需执行；下载使用一次性 HttpOnly 票据，不在地址栏或本地存储中暴露凭据。支持 Web Locks 的浏览器会跨标签页排队；请勿并行下载。</p>
          </div>
          <Button
            type="button"
            variant="secondary"
            onClick={() => setCleanupOpen(true)}
            disabled={!data.write_enabled || cleanupItems.length === 0 || actionsDisabled}
          >
            清理旧归档
          </Button>
        </div>

        {data.items === null ? (
          <EmptyPanel
            title="归档列表暂不可用"
            description="备份状态仅部分返回，请查看上方错误并稍后刷新。"
          />
        ) : items.length === 0 ? (
          <EmptyPanel
            title="暂无备份归档"
            description="写面开启时可立即发起一次手动备份；任务完成后归档会出现在这里。"
          />
        ) : (
          <ul className={styles.archiveList} aria-label="备份归档列表">
            {items.map((item) => {
              const latest = isLatest(item, data.latest);
              const entry = verification[item.name];
              const result = entry?.identity === backupItemIdentity(item) ? entry.result : null;
              return (
                <li className={styles.archiveItem} key={item.name} aria-label={item.name}>
                  <div className={styles.archiveMain}>
                    <div className={styles.archiveTitle}>
                      <code>{item.name}</code>
                      {latest ? <span className={styles.latestBadge}>最新 · 受保护</span> : null}
                    </div>
                    <dl className={styles.archiveFacts}>
                      <div><dt>类型</dt><dd>{item.kind || "—"}</dd></div>
                      <div><dt>大小</dt><dd>{formatBytes(item.bytes)}</dd></div>
                      <div><dt>修改时间</dt><dd>{formatTimestamp(item.mtime)}</dd></div>
                      <div><dt>年龄</dt><dd>{formatAge(item.age_h)}</dd></div>
                      <div><dt>校验文件</dt><dd>{item.has_sha256 ? "已存在" : "缺失"}</dd></div>
                    </dl>
                    {result ? (
                      <Alert {...verifyAlertCopy(result)}>
                        <p>{checksumStatusCopy[result.checksum] ?? `未知校验状态：${String(result.checksum)}`}</p>
                        <dl className={styles.verifyFacts}>
                          <div>
                            <dt>归档类型</dt>
                            <dd><code>{result.kind || "—"}</code></dd>
                          </div>
                          <div>
                            <dt>校验状态</dt>
                            <dd>
                              <code>{result.status || "—"}</code>
                              {result.status && verifyStatusCopy[result.status]
                                ? ` · ${verifyStatusCopy[result.status]}`
                                : ""}
                            </dd>
                          </div>
                          {result.error ? (
                            <div>
                              <dt>错误</dt>
                              <dd>{result.error}</dd>
                            </div>
                          ) : null}
                        </dl>
                      </Alert>
                    ) : null}
                  </div>
                  <div className={styles.archiveActions}>
                    <Button
                      type="button"
                      variant="ghost"
                      aria-label={`校验归档 ${item.name}`}
                      onClick={() => void verifyItem(item)}
                      disabled={actionsDisabled}
                    >
                      {busy === `verify:${item.name}` ? <Spinner label="正在校验" /> : null}
                      校验
                    </Button>
                    <Button
                      type="button"
                      variant="secondary"
                      aria-label={`下载归档 ${item.name}`}
                      onClick={() => void startDownload(item)}
                      disabled={actionsDisabled}
                    >
                      {busy === `download:${item.name}` ? <Spinner label="正在发起下载" /> : null}
                      下载
                    </Button>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <section className={styles.restorePanel} aria-labelledby="restore-risk-title">
        <div>
          <span className="mono">RESTORE / MANUAL ONLY</span>
          <h2 id="restore-risk-title">恢复不在 Web 执行</h2>
          <p>
            当前 API 没有恢复端点，也不提供上传覆盖生产库的入口。请先校验归档，再由授权人员通过 SSH/CLI 按运行手册恢复。
          </p>
        </div>
        <Button type="button" variant="secondary" onClick={openRestoreRisk} disabled={actionsDisabled}>
          查看恢复风险与步骤
        </Button>
      </section>

      <Drawer
        open={cleanupOpen}
        title="清理旧归档"
        eyebrow="ARCHIVE / PRUNE"
        size="wide"
        closeLabel="关闭清理面板"
        busy={isBusy}
        onClose={() => {
          if (!actionsDisabled) setCleanupOpen(false);
        }}
      >
        <div className={styles.drawerContent}>
          <Alert tone="warning" title="删除不可撤销">
            每次清理都会永久删除归档及其 .sha256 文件，并需要单独完成两段确认。最新一份归档不会出现在此列表。
          </Alert>
          {!data.write_enabled ? (
            <EmptyPanel title="写面当前关闭" description="启用 Web 写面后才能清理归档。" />
          ) : cleanupItems.length === 0 ? (
            <EmptyPanel title="没有可清理的旧归档" description="只有最新归档，或归档列表暂不可用。" />
          ) : (
            <ul className={styles.cleanupList}>
              {cleanupItems.map((item) => (
                <li key={item.name}>
                  <div className={styles.cleanupMain}>
                    <code>{item.name}</code>
                    <span>{formatBytes(item.bytes)} · {formatTimestamp(item.mtime)}</span>
                  </div>
                  <Button
                    type="button"
                    variant="danger"
                    aria-label={`清理归档 ${item.name}`}
                    onClick={() => void startDelete(item)}
                    disabled={actionsDisabled}
                  >
                    {busy === `delete:${item.name}` ? <Spinner label="正在发起清理" /> : null}
                    清理此归档
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </Drawer>

      <ConfirmDialog
        open={confirmation !== null}
        title={copy?.title ?? "确认操作"}
        summary={copy?.summary ?? ""}
        confirmLabel={copy?.confirmLabel ?? "确认"}
        tone={copy?.tone ?? "primary"}
        warning={copy?.warning}
        busy={isConfirming}
        onCancel={() => {
          if (!isBusy) setConfirmation(null);
        }}
        onConfirm={() => void confirmAction()}
      >
        {confirmation ? (
          <dl className={styles.confirmFacts}>
            {confirmation.kind === "run" ? (
              <>
                <div><dt>归档目录</dt><dd><code>{confirmation.challenge.dir}</code></dd></div>
                <div><dt>保留数量</dt><dd>{formatNumber(confirmation.challenge.keep)}</dd></div>
                <div><dt>镜像目录</dt><dd><code>{confirmation.challenge.mirror_dir || "未配置"}</code></dd></div>
              </>
            ) : (
              <>
                <div><dt>归档</dt><dd><code>{confirmation.challenge.name}</code></dd></div>
                <div><dt>大小</dt><dd>{formatBytes(confirmation.challenge.bytes)}</dd></div>
                <div><dt>修改时间</dt><dd>{formatTimestamp(confirmation.challenge.mtime)}</dd></div>
              </>
            )}
            <div><dt>确认有效期</dt><dd>{confirmation.challenge.expires_in} 秒</dd></div>
          </dl>
        ) : null}
      </ConfirmDialog>

      <Modal
        open={restoreOpen}
        title="恢复风险确认"
        eyebrow="RESTORE / ACKNOWLEDGE"
        closeLabel="关闭恢复风险说明"
        onClose={() => setRestoreOpen(false)}
      >
        <div className={styles.restoreContent}>
          <Alert tone="danger" title="当前没有 Web 恢复 API">
            此页面不会发送恢复请求，也不提供上传、覆盖或回滚按钮。真实恢复必须由授权人员通过 SSH/CLI 按运行手册执行。
          </Alert>
          <ol className={styles.riskList}>
            <li>
              <strong>数据覆盖范围</strong>
              <p>恢复可能覆盖当前聊天记录、知识库、人格和运行数据。先确认目标环境、归档内容与停机窗口。</p>
            </li>
            <li>
              <strong>不可撤销与回退</strong>
              <p>覆盖后没有自动撤销能力。执行前必须保留独立备份或快照，并明确回退步骤与负责人。</p>
            </li>
            <li>
              <strong>完整性与顺序</strong>
              <p>先校验归档 SHA-256，再按运行手册处理服务停止、文件恢复、权限与启动验证；不要跳过校验直接覆盖。</p>
            </li>
            <li>
              <strong>生产边界</strong>
              <p>本页面不连接生产库，也不接受数据库凭据。任何生产恢复都应在受控 SSH/CLI 流程中完成并留下审计记录。</p>
            </li>
          </ol>
          {data.latest ? (
            <dl className={styles.confirmFacts}>
              <div><dt>当前最新归档</dt><dd><code>{data.latest.name}</code></dd></div>
              <div><dt>校验文件</dt><dd>{data.latest.has_sha256 ? "已存在" : "缺失"}</dd></div>
            </dl>
          ) : null}
          <label className={styles.acknowledgeRow}>
            <input
              type="checkbox"
              checked={restoreAcknowledged}
              onChange={(event) => setRestoreAcknowledged(event.target.checked)}
            />
            <span>我理解上述风险，并确认恢复只能由授权人员通过 SSH/CLI 按运行手册执行。</span>
          </label>
          <p className={styles.finePrint}>
            此确认只表示当前页面已阅读风险，不执行恢复，也不替代后端审计或变更确认。
          </p>
          <div className={styles.modalActions}>
            <Button type="button" variant="ghost" onClick={() => setRestoreOpen(false)}>关闭</Button>
            <Button
              type="button"
              variant="danger"
              disabled={!restoreAcknowledged}
              onClick={acknowledgeRestoreRisk}
            >
              确认已知悉
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  );
}
