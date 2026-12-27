import { useEffect, useRef, useState, type FormEvent } from "react";
import { useSearchParams } from "react-router-dom";
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { PageHeader } from "../../components/PageHeader";
import { EmptyPanel, ErrorPanel, LoadingPanel } from "../../components/StateViews";
import { downloadLogFile, saveLogFileToDisk, supportsLogFileStreaming } from "./api";
import { useLogFeed, useLogFilesQuery } from "./queries";
import {
  DEFAULT_LOG_BYTES,
  LOG_BYTE_WINDOWS,
  LOG_FILE_PATTERN,
  LOG_LEVELS,
  LOG_DOWNLOAD_WARN_BYTES,
  MAX_GREP_LENGTH,
  MAX_LOG_DOWNLOAD_BYTES,
  MAX_LOG_LINES,
  MAX_MODULE_LENGTH,
  type LogByteWindow,
  type LogFeedMeta,
} from "./types";
import styles from "./LogsPage.module.css";

const DEFAULT_FILE = "agent.log";

function parseFile(value: string | null): string {
  const candidate = (value ?? "").trim();
  return LOG_FILE_PATTERN.test(candidate) ? candidate : DEFAULT_FILE;
}

function parseLevel(value: string | null): string {
  const candidate = (value ?? "").trim().toUpperCase();
  return (LOG_LEVELS as readonly string[]).includes(candidate) ? candidate : "";
}

function parseBytes(value: string | null): LogByteWindow {
  const parsed = Number(value);
  return (LOG_BYTE_WINDOWS as readonly number[]).includes(parsed)
    ? (parsed as LogByteWindow)
    : DEFAULT_LOG_BYTES;
}

function formatBytes(bytes: number | undefined): string {
  if (typeof bytes !== "number" || !Number.isFinite(bytes)) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MiB`;
}

function formatTimestamp(value: number | string | undefined): string {
  if (value === undefined) return "—";
  if (typeof value === "string") return value;
  if (!Number.isFinite(value)) return "—";
  const milliseconds = value < 1e12 ? value * 1000 : value;
  try {
    return new Date(milliseconds).toLocaleString("zh-CN", { hour12: false });
  } catch {
    return String(value);
  }
}

function levelToneClass(level: string): string {
  if (level === "ERROR" || level === "CRITICAL") return styles.levelDanger;
  if (level === "WARNING") return styles.levelWarning;
  if (level === "DEBUG") return styles.levelDebug;
  return styles.levelInfo;
}

function offsetLabel(meta: LogFeedMeta | null): string {
  if (!meta) return "—";
  const start = meta.startOffset ?? 0;
  const end = meta.endOffset;
  if (typeof end !== "number" || !Number.isFinite(end)) return "—";
  return `${start}–${end}`;
}

export function LogsPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const file = parseFile(searchParams.get("file"));
  const level = parseLevel(searchParams.get("level"));
  const bytes = parseBytes(searchParams.get("bytes"));
  const pinLatest = searchParams.get("pin") === "1";
  const autoRefresh = searchParams.get("auto") === "1" || pinLatest;
  const [moduleFilter, setModuleFilter] = useState("");
  const [grepFilter, setGrepFilter] = useState("");
  const [moduleDraft, setModuleDraft] = useState("");
  const [grepDraft, setGrepDraft] = useState("");
  const hasLegacySensitiveParams = searchParams.has("module") || searchParams.has("grep");

  useEffect(() => {
    if (!hasLegacySensitiveParams) return;
    const next = new URLSearchParams(searchParams);
    next.delete("module");
    next.delete("grep");
    setSearchParams(next, { replace: true });
  }, [hasLegacySensitiveParams, searchParams, setSearchParams]);

  const filesQuery = useLogFilesQuery();
  const feed = useLogFeed({
    file,
    level: level || undefined,
    module: moduleFilter || undefined,
    grep: grepFilter || undefined,
    bytes,
    autoRefresh,
  });

  const [formError, setFormError] = useState<string | null>(null);
  const [downloading, setDownloading] = useState(false);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const [downloadNotice, setDownloadNotice] = useState<string | null>(null);
  const downloadAbortRef = useRef<AbortController | null>(null);
  const listRef = useRef<HTMLOListElement>(null);

  useEffect(() => {
    return () => {
      downloadAbortRef.current?.abort();
    };
  }, []);

  const files = filesQuery.data?.files ?? [];
  const fileNames = files.map((item) => item.name);
  if (!fileNames.includes(file)) {
    fileNames.unshift(file);
  }
  const selectedFile = files.find((item) => item.name === file);
  const selectedFileSize = selectedFile?.size;
  const downloadTooLarge =
    typeof selectedFileSize === "number" && selectedFileSize > MAX_LOG_DOWNLOAD_BYTES;
  const downloadSizeUnknown =
    !filesQuery.isPending && typeof selectedFileSize !== "number";
  const showDownloadWarning =
    downloadTooLarge ||
    downloadSizeUnknown ||
    (typeof selectedFileSize === "number" && selectedFileSize >= LOG_DOWNLOAD_WARN_BYTES);

  function updateParams(mutate: (next: URLSearchParams) => void) {
    const next = new URLSearchParams(searchParams);
    mutate(next);
    setSearchParams(next, { replace: true });
  }

  function setParam(key: string, value: string, defaultValue: string) {
    updateParams((next) => {
      if (!value || value === defaultValue) {
        next.delete(key);
      } else {
        next.set(key, value);
      }
    });
  }

  function handleFileChange(value: string) {
    setParam("file", parseFile(value), DEFAULT_FILE);
  }

  function handleLevelChange(value: string) {
    const parsed = parseLevel(value);
    setParam("level", parsed, "");
  }

  function handleBytesChange(value: string) {
    const parsed = parseBytes(value);
    setParam("bytes", String(parsed), String(DEFAULT_LOG_BYTES));
  }

  function handleAutoChange(checked: boolean) {
    updateParams((next) => {
      if (checked) {
        next.set("auto", "1");
      } else {
        next.delete("auto");
        next.delete("pin");
      }
    });
  }

  function handlePinChange(checked: boolean) {
    updateParams((next) => {
      if (checked) {
        next.set("pin", "1");
        next.set("auto", "1");
      } else {
        next.delete("pin");
      }
    });
  }

  function handleApplyFilters(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const nextModule = moduleDraft.trim().slice(0, MAX_MODULE_LENGTH);
    const nextGrep = grepDraft.trim();
    if (nextGrep.length > MAX_GREP_LENGTH) {
      setFormError(`原文筛选最多 ${MAX_GREP_LENGTH} 个字符。`);
      return;
    }
    setFormError(null);
    setModuleFilter(nextModule);
    setGrepFilter(nextGrep);
  }

  function handleResetFilters() {
    setFormError(null);
    setModuleDraft("");
    setGrepDraft("");
    setModuleFilter("");
    setGrepFilter("");
    updateParams((next) => {
      next.delete("file");
      next.delete("level");
      next.delete("module");
      next.delete("grep");
      next.delete("bytes");
    });
  }

  function handleRefresh() {
    feed.refresh();
    void filesQuery.refetch();
  }

  async function handleDownload() {
    if (downloadTooLarge) return;
    setDownloading(true);
    setDownloadError(null);
    setDownloadNotice(null);
    downloadAbortRef.current?.abort();
    const controller = new AbortController();
    downloadAbortRef.current = controller;
    try {
      if (supportsLogFileStreaming()) {
        const savedName = await saveLogFileToDisk(file, controller.signal);
        if (controller.signal.aborted) return;
        setDownloadNotice(`已流式保存 ${savedName} 到所选位置，请妥善保存。`);
      } else {
        const blob = await downloadLogFile(file, controller.signal);
        const href = URL.createObjectURL(blob);
        const anchor = document.createElement("a");
        anchor.href = href;
        anchor.download = file;
        anchor.rel = "noopener";
        document.body.appendChild(anchor);
        anchor.click();
        anchor.remove();
        window.setTimeout(() => URL.revokeObjectURL(href), 0);
        if (controller.signal.aborted) return;
        setDownloadNotice(`已开始下载 ${file}，请妥善保存。`);
      }
    } catch (caught) {
      if (controller.signal.aborted) return;
      if (
        (caught instanceof DOMException && caught.name === "AbortError") ||
        (caught instanceof Error && caught.name === "AbortError")
      ) {
        return;
      }
      setDownloadError(caught instanceof Error ? caught.message : "日志下载失败。");
    } finally {
      if (downloadAbortRef.current === controller) {
        downloadAbortRef.current = null;
      }
      if (!controller.signal.aborted) {
        setDownloading(false);
      }
    }
  }

  const fileErrors = filesQuery.data?.errors ?? [];
  const filesEmpty = filesQuery.isSuccess && files.length === 0;
  const updatedAt = feed.meta?.generatedAt;
  const renderedLines = feed.lines.slice(-MAX_LOG_LINES);
  const lastLineId = renderedLines[renderedLines.length - 1]?.id ?? "";

  useEffect(() => {
    if (!pinLatest || !feed.isVisible) return;
    const list = listRef.current;
    if (list) list.scrollTop = list.scrollHeight;
  }, [pinLatest, feed.isVisible, file, lastLineId, renderedLines.length]);

  return (
    <div className={styles.page} data-testid="logs-page">
      <PageHeader
        code="12"
        title="日志"
        description="按文件、级别、模块前缀与原文子串读取运行日志；仅在当前窗口内筛选，支持按字节游标增量刷新。"
        actions={
          <div className={styles.headerActions}>
            <span className={styles.updatedAt}>
              {updatedAt !== undefined
                ? `生成于 ${formatTimestamp(updatedAt)}`
                : "尚未读取"}
            </span>
            <Button
              onClick={handleRefresh}
              disabled={feed.isFetching}
              aria-busy={feed.isFetching}
            >
              {feed.isFetching ? "读取中…" : "刷新日志"}
            </Button>
            <Button
              onClick={() => void handleDownload()}
              disabled={downloading || downloadTooLarge || filesQuery.isPending}
            >
              {downloading ? "下载中…" : "下载日志"}
            </Button>
          </div>
        }
      />

      <Alert tone="info" title="敏感信息提示">
        日志未脱敏，可能包含密钥、用户隐私或聊天原文；页面仅按纯文本展示。请勿将日志内容写入公开渠道或截图外传。
      </Alert>

      {downloadTooLarge ? (
        <Alert tone="danger" title="日志文件过大">
          日志文件超过 200 MiB 下载上限（当前 {formatBytes(selectedFileSize)}）。请先轮转或清理日志。
        </Alert>
      ) : showDownloadWarning ? (
        <Alert tone="warning" title="下载大小提醒">
          {downloadSizeUnknown
            ? "暂时无法确认文件大小；下载仍受 200 MiB 上限限制。"
            : `当前文件大小为 ${formatBytes(selectedFileSize)}，下载上限为 200 MiB，请确认后再下载。`}
        </Alert>
      ) : null}

      {downloadError ? (
        <Alert tone="danger" title="日志下载失败">
          {downloadError}
        </Alert>
      ) : null}
      {downloadNotice ? (
        <Alert tone="success" title="下载已开始">
          {downloadNotice}
        </Alert>
      ) : null}
      {filesQuery.isError ? (
        <Alert tone="warning" title="日志文件列表读取失败">
          <p>
            {filesQuery.error?.message ?? "无法读取日志文件列表。"}
            {filesQuery.data ? " 当前仍显示上次成功读取的文件列表。" : ""}
          </p>
        </Alert>
      ) : null}
      {fileErrors.length > 0 ? (
        <Alert tone="warning" title="部分日志文件读取失败">
          <ul className={styles.errorList}>
            {fileErrors.map((item, index) => (
              <li key={`${item}-${index}`}>{item}</li>
            ))}
          </ul>
        </Alert>
      ) : null}

      {filesEmpty ? (
        <EmptyPanel title="暂无日志文件" description="未发现 agent.log 或按日期轮转的日志文件。">
          <Button onClick={() => void filesQuery.refetch()}>重新读取文件列表</Button>
        </EmptyPanel>
      ) : (
        <>
          <section className={styles.filters} aria-label="日志筛选">
            <form className={styles.filterForm} onSubmit={handleApplyFilters}>
              <div className={styles.field}>
                <label htmlFor="log-file">日志文件</label>
                <select
                  id="log-file"
                  value={file}
                  onChange={(event) => handleFileChange(event.target.value)}
                  disabled={filesQuery.isPending}
                >
                  {fileNames.map((name) => {
                    const info = files.find((item) => item.name === name);
                    const suffix = info
                      ? `${info.current ? "（当前）" : ""} · ${formatBytes(info.size)}`
                      : "（文件列表未收录）";
                    return (
                      <option key={name} value={name}>
                        {name}
                        {suffix}
                      </option>
                    );
                  })}
                </select>
                {filesQuery.isPending ? (
                  <span className={styles.hint} role="status">
                    正在读取日志文件列表…
                  </span>
                ) : null}
              </div>

              <div className={styles.field}>
                <label htmlFor="log-level">级别筛选</label>
                <select
                  id="log-level"
                  value={level}
                  onChange={(event) => handleLevelChange(event.target.value)}
                >
                  <option value="">全部级别</option>
                  {LOG_LEVELS.map((item) => (
                    <option key={item} value={item}>
                      {item}
                    </option>
                  ))}
                </select>
              </div>

              <div className={styles.field}>
                <label htmlFor="log-bytes">读取窗口</label>
                <select
                  id="log-bytes"
                  value={bytes}
                  onChange={(event) => handleBytesChange(event.target.value)}
                >
                  {LOG_BYTE_WINDOWS.map((size) => (
                    <option key={size} value={size}>
                      {size === DEFAULT_LOG_BYTES
                        ? "64 KiB（默认）"
                        : size === 131072
                          ? "128 KiB"
                          : "256 KiB"}
                    </option>
                  ))}
                </select>
                <span className={styles.hint}>
                  仅加载文件尾部窗口，页面最多保留 {MAX_LOG_LINES} 行。
                </span>
              </div>

              <div className={styles.field}>
                <label htmlFor="log-module">模块前缀</label>
                <input
                  id="log-module"
                  name="module"
                  type="text"
                  value={moduleDraft}
                  onChange={(event) => setModuleDraft(event.target.value)}
                  maxLength={MAX_MODULE_LENGTH}
                  placeholder="例如 agentcore.llm"
                  autoComplete="off"
                  className={styles.input}
                />
              </div>

              <div className={styles.field}>
                <label htmlFor="log-grep">原文筛选</label>
                <input
                  id="log-grep"
                  name="grep"
                  type="text"
                  value={grepDraft}
                  onChange={(event) => setGrepDraft(event.target.value)}
                  maxLength={MAX_GREP_LENGTH}
                  placeholder="按原文子串匹配"
                  autoComplete="off"
                  aria-describedby="log-grep-hint"
                  className={styles.input}
                />
                <span id="log-grep-hint" className={styles.hint}>
                  按字面量匹配，最多 {MAX_GREP_LENGTH} 个字符；筛选只作用于当前窗口。
                </span>
              </div>

              <div className={styles.formActions}>
                <Button type="submit" variant="primary">
                  应用筛选
                </Button>
                <Button type="button" onClick={handleResetFilters}>
                  清除筛选
                </Button>
              </div>

              <div className={styles.autoRefresh}>
                <label htmlFor="log-auto" className={styles.checkboxLabel}>
                  <input
                    id="log-auto"
                    type="checkbox"
                    checked={autoRefresh}
                    onChange={(event) => handleAutoChange(event.target.checked)}
                  />
                  <span>自动刷新（每 3 秒）</span>
                </label>
                <span id="log-auto-hint" className={styles.hint}>
                  仅在页面激活且可见时运行；开启“固定最新”会同步开启持续刷新并自动跟随列表底部。
                </span>
              </div>
            </form>
            {formError ? (
              <Alert tone="danger" title="筛选参数有误">
                {formError}
              </Alert>
            ) : null}
          </section>

          {feed.error && !feed.hasLoaded && feed.lines.length === 0 ? (
            <ErrorPanel
              title="日志读取失败"
              message={feed.error.message}
              onRetry={feed.refresh}
            />
          ) : !feed.hasLoaded ? (
            <LoadingPanel label="正在读取日志" />
          ) : (
            <>
              {feed.error ? (
                <Alert tone="danger" title="日志刷新失败">
                  当前显示上次成功读取的日志：{feed.error.message}
                </Alert>
              ) : null}
              {feed.errors.length > 0 ? (
                <Alert tone="warning" title="部分日志读取失败">
                  <ul className={styles.errorList}>
                    {feed.errors.map((item, index) => (
                      <li key={`${item}-${index}`}>{item}</li>
                    ))}
                  </ul>
                </Alert>
              ) : null}

              <section className={styles.metaPanel} aria-label="日志窗口信息">
                <dl className={styles.metaList}>
                  <div>
                    <dt>文件</dt>
                    <dd className="mono">{feed.meta?.file ?? file}</dd>
                  </div>
                  <div>
                    <dt>文件大小</dt>
                    <dd>{formatBytes(feed.meta?.size)}</dd>
                  </div>
                  <div>
                    <dt>本次返回</dt>
                    <dd>{feed.meta?.returned ?? "—"} 行</dd>
                  </div>
                  <div>
                    <dt>已载入</dt>
                    <dd>{renderedLines.length} 行</dd>
                  </div>
                  <div>
                    <dt>字节范围</dt>
                    <dd className="mono">{offsetLabel(feed.meta)}</dd>
                  </div>
                </dl>
                <div className={styles.metaBadges}>
                  {feed.meta?.truncated ? (
                    <span className={styles.badge}>仅尾部窗口</span>
                  ) : null}
                  {feed.meta?.reset ? (
                    <span className={styles.badgeWarning}>游标失效，已回到日志尾部</span>
                  ) : null}
                  {pinLatest ? (
                    <span className={styles.badgeInfo}>
                      {feed.isVisible
                        ? "固定最新 · 持续刷新中"
                        : "固定最新 · 页面隐藏已暂停"}
                    </span>
                  ) : autoRefresh ? (
                    <span className={styles.badgeInfo}>
                      {feed.isVisible ? "自动刷新已开启" : "页面隐藏，自动刷新已暂停"}
                    </span>
                  ) : (
                    <span className={styles.badge}>自动刷新已关闭</span>
                  )}
                  {feed.isFetching ? (
                    <span role="status" className={styles.fetching}>
                      增量读取中…
                    </span>
                  ) : null}
                </div>
                {feed.meta?.reset ? (
                  <p className={styles.resetNotice} role="status">
                    文件已轮转或被截断，游标失效，当前显示重新读取的尾部窗口。
                  </p>
                ) : null}
              </section>

              <section className={styles.logPanel} aria-label="日志行列表">
                <div className={styles.logToolbar}>
                  <label htmlFor="log-pin" className={styles.pinLabel}>
                    <input
                      id="log-pin"
                      type="checkbox"
                      checked={pinLatest}
                      aria-describedby="log-pin-hint"
                      onChange={(event) => handlePinChange(event.target.checked)}
                    />
                    <span>固定最新</span>
                  </label>
                  <span id="log-pin-hint" className={styles.pinHint}>
                    {pinLatest
                      ? feed.isVisible
                        ? "持续刷新中，自动跟随最新日志"
                        : "页面隐藏，持续刷新已暂停"
                      : "开启后每 3 秒增量刷新并自动滚动到最新日志"}
                  </span>
                </div>
                {renderedLines.length === 0 ? (
                  <EmptyPanel
                    title="窗口内没有匹配的日志行"
                    description="当前读取窗口内没有匹配的日志行，可尝试放宽级别、模块或原文筛选，或选择更大的读取窗口。"
                  />
                ) : (
                  <ol ref={listRef} className={styles.logList} aria-label="日志行">
                    {renderedLines.map((line) => (
                      <li
                        key={line.id}
                        className={styles.logRow}
                        data-level={line.level}
                      >
                        <span className={styles.timestamp}>{line.ts}</span>
                        <span
                          className={`${styles.level} ${levelToneClass(line.level)}`}
                        >
                          {line.level}
                        </span>
                        <span className={styles.logger}>{line.logger}</span>
                        <span className={styles.message}>{line.msg}</span>
                      </li>
                    ))}
                  </ol>
                )}
              </section>
            </>
          )}
        </>
      )}
    </div>
  );
}
