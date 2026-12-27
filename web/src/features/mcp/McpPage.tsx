import { useRef, useState } from "react";
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { Modal } from "../../components/Modal";
import { PageHeader } from "../../components/PageHeader";
import { Spinner } from "../../components/Spinner";
import { EmptyPanel, ErrorPanel, LoadingPanel } from "../../components/StateViews";
import { useToast } from "../../components/Toast";
import { apiErrorMessage } from "../../lib/api/settings";
import { useSettingsQuery } from "../settings/queries";
import { mcpErrorMessage } from "./api";
import { McpServerEditor } from "./McpServerEditor";
import { useMcpServerMutation } from "./queries";
import type {
  McpConfirmation,
  McpMutationInput,
  McpMutationResult,
  McpRuntimeStatus,
  McpServer,
  McpServerInput,
  McpSettings,
} from "./types";
import styles from "./McpPage.module.css";

const MCP_POLL_MS = 5_000;

interface ActionMeta {
  kind: "save" | "delete" | "test" | "toggle";
  title: string;
  summary: string;
  confirmLabel: string;
  tone: "primary" | "danger";
  warning: string;
}

interface ConfirmationState {
  input: McpMutationInput;
  result: McpConfirmation;
  meta: ActionMeta;
}

interface EditorState {
  server: McpServer | null;
  runtime: McpRuntimeStatus | undefined;
  configSignature: string;
  generation: number;
}

function serverConfigSignature(servers: McpServer[]): string {
  return JSON.stringify(servers.map((server) => ({
    id: server.id,
    revision: server.revision,
    name: server.name,
    transport: server.transport,
    enabled: server.enabled,
    endpoint: server.endpoint,
    header_names: server.header_names,
    token_set: server.token_set,
    command: server.command,
    args: server.args,
    env_names: server.env_names,
    cwd: server.cwd,
    connect_timeout: server.connect_timeout,
    read_timeout: server.read_timeout,
    reconnect_initial: server.reconnect_initial,
    reconnect_max: server.reconnect_max,
    allowed_roots: server.allowed_roots,
    sampling_enabled: server.sampling_enabled,
    elicitation_enabled: server.elicitation_enabled,
  })));
}

function asMcpSettings(value: unknown): McpSettings | null {
  if (!value || typeof value !== "object") return null;
  const candidate = value as Partial<McpSettings>;
  if (!Array.isArray(candidate.servers)) return null;
  return {
    effective: "boot",
    servers: candidate.servers as McpServer[],
    runtime: candidate.runtime && typeof candidate.runtime === "object"
      ? candidate.runtime as McpSettings["runtime"]
      : {},
    degraded: candidate.degraded === true,
    error: typeof candidate.error === "string" ? candidate.error : undefined,
  };
}

function serverInput(server: McpServer, enabled = server.enabled): McpServerInput {
  const input: McpServerInput = {
    id: server.id,
    name: server.name,
    transport: server.transport,
    enabled,
    allowed_roots: server.allowed_roots,
    connect_timeout: server.connect_timeout,
    read_timeout: server.read_timeout,
    reconnect_initial: server.reconnect_initial,
    reconnect_max: server.reconnect_max,
    sampling_enabled: server.sampling_enabled,
    elicitation_enabled: server.elicitation_enabled,
  };
  if (server.transport === "stdio") {
    input.command = server.command;
    input.args = server.args;
    input.cwd = server.cwd;
  } else {
    input.url = server.endpoint;
  }
  return input;
}

function previewValue(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "boolean") return value ? "是" : "否";
  if (Array.isArray(value)) return value.length ? value.join(", ") : "—";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function previewEntries(preview: Record<string, unknown>): Array<[string, string]> {
  const secretKeys = new Set(["token", "headers", "env"]);
  return Object.entries(preview)
    .filter(([key]) => !secretKeys.has(key.toLowerCase()))
    .map(([key, value]) => [key, previewValue(value)]);
}

export function McpPage() {
  const settings = useSettingsQuery(MCP_POLL_MS);
  const mutation = useMcpServerMutation();
  const { toast } = useToast();
  const [editor, setEditor] = useState<EditorState | null>(null);
  const editorGeneration = useRef(0);
  const [confirmation, setConfirmation] = useState<ConfirmationState | null>(null);
  const [stdioConsent, setStdioConsent] = useState<McpServer | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [probe, setProbe] = useState<{ tone: "success" | "danger"; detail: string } | null>(null);

  const mcp = asMcpSettings(settings.data?.mcp);
  const configSignature = serverConfigSignature(mcp?.servers ?? []);
  const editorStale = editor !== null && editor.configSignature !== configSignature;

  function snapshotEditor(server: McpServer | null): EditorState {
    editorGeneration.current += 1;
    return {
      server,
      runtime: server ? mcp?.runtime[server.id] : undefined,
      configSignature,
      generation: editorGeneration.current,
    };
  }

  function openEditor(server: McpServer | null) {
    if (busy) return;
    setError("");
    setEditor(snapshotEditor(server));
  }

  function reloadEditor() {
    if (!editor || busy) return;
    if (editor.server && !mcp?.servers.some((server) => server.id === editor.server?.id)) {
      setEditor(null);
      setError("原 MCP Server 已不存在；请基于最新列表重新创建或选择其他 Server。");
      return;
    }
    const current = editor.server
      ? mcp?.servers.find((server) => server.id === editor.server?.id) ?? null
      : null;
    setError("");
    setEditor(snapshotEditor(current));
  }

  function finishResult(result: McpMutationResult, meta: ActionMeta) {
    if ("need_confirm" in result) return;
    if ("action" in result) {
      toast(`${meta.title}完成；重启后生效。`, "success");
      setConfirmation(null);
      if (meta.kind === "save" || meta.kind === "toggle") setEditor(null);
      return;
    }
    setProbe({
      tone: result.ok ? "success" : "danger",
      detail: result.detail || (result.ok ? "连接正常。" : "连接失败。"),
    });
    toast(result.detail || (result.ok ? "连接测试通过" : "连接测试失败"), result.ok ? "success" : "error");
    setConfirmation(null);
  }

  async function runAction(input: McpMutationInput, meta: ActionMeta) {
    if (busy) return;
    setBusy(meta.kind);
    setError("");
    setProbe(null);
    try {
      const result = await mutation.mutateAsync(input);
      if ("need_confirm" in result) {
        setConfirmation({ input, result, meta });
      } else {
        finishResult(result, meta);
      }
    } catch (cause) {
      const message = mcpErrorMessage(cause);
      setError(message);
      toast(message, "error");
    } finally {
      setBusy("");
    }
  }

  async function confirmAction() {
    if (!confirmation || busy) return;
    setBusy("confirm");
    setError("");
    try {
      const result = await mutation.mutateAsync({
        ...confirmation.input,
        confirm_token: confirmation.result.confirm_token,
        confirm_nonce: confirmation.result.confirm_nonce,
      });
      if ("need_confirm" in result) {
        setConfirmation({ ...confirmation, result });
      } else {
        finishResult(result, confirmation.meta);
      }
    } catch (cause) {
      const message = mcpErrorMessage(cause);
      setError(message);
      toast(message, "error");
      setConfirmation(null);
    } finally {
      setBusy("");
    }
  }

  function saveEditor(input: McpMutationInput) {
    if (!editor) return;
    const snapshot = editor.server;
    const transportChanged = Boolean(
      snapshot && input.server && snapshot.transport !== input.server.transport,
    );
    const switchWarning = transportChanged
      ? " 切换传输类型会清理旧传输类型专属配置与凭据（旧凭据将被删除），确认前请核对归一化预览。"
      : "";
    void runAction({
      ...input,
      expected_exists: snapshot !== null,
      expected_rev: snapshot?.revision ?? null,
    }, {
      kind: "save",
      title: snapshot ? "确认保存 MCP Server 修改" : "确认新增 MCP Server",
      summary: snapshot ? "即将更新这条 MCP Server 配置。" : "即将新增一条 MCP Server 配置。",
      confirmLabel: "确认保存",
      tone: "primary",
      warning: `保存前会备份 mcp-servers.json 并写入审计；保存后不会热切换运行连接，必须重启。${switchWarning}`,
    });
  }

  function toggleServer(server: McpServer) {
    void runAction({
      action: "save",
      expected_exists: true,
      expected_rev: server.revision,
      server: serverInput(server, !server.enabled),
    }, {
      kind: "toggle",
      title: `${server.enabled ? "停用" : "启用"} MCP Server`,
      summary: `即将${server.enabled ? "停用" : "启用"} ${server.name}。`,
      confirmLabel: "确认保存",
      tone: "primary",
      warning: "启停同样会备份配置并写入审计；运行连接不会热切换，必须重启后生效。",
    });
  }

  function deleteServer(server: McpServer) {
    void runAction({ action: "delete", id: server.id, expected_exists: true, expected_rev: server.revision }, {
      kind: "delete",
      title: "删除 MCP Server",
      summary: `即将删除 ${server.name}（${server.id}）。`,
      confirmLabel: "确认删除",
      tone: "danger",
      warning: "删除前会备份配置，但没有 Web 恢复入口；删除不可撤销，且需要重启。",
    });
  }

  function testServer(server: McpServer) {
    if (busy) return;
    if (!server.enabled) {
      toast("该 MCP Server 已停用；请先启用并重启后再测试连接。", "error");
      return;
    }
    if (server.transport === "stdio") {
      setStdioConsent(server);
      return;
    }
    void runAction({ action: "test", id: server.id, expected_exists: true, expected_rev: server.revision }, {
      kind: "test",
      title: "测试 MCP 连接",
      summary: `即将真实连接 ${server.name}。`,
      confirmLabel: "确认测试",
      tone: "primary",
      warning: "测试会真实发起网络连接，不是纯校验。结果不确定时不会自动重试。",
    });
  }

  function approveStdioTest() {
    if (!stdioConsent || busy) return;
    const server = stdioConsent;
    setStdioConsent(null);
    void runAction({
      action: "test",
      id: server.id,
      allow_stdio_test: true,
      expected_exists: true,
      expected_rev: server.revision,
    }, {
      kind: "test",
      title: "测试 stdio MCP 连接",
      summary: `即将为 ${server.name} 启动临时本地进程并等待 ready。`,
      confirmLabel: "确认测试",
      tone: "primary",
      warning: "stdio 测试会真实启动本地进程，不是纯校验。进程会在测试后停止；结果不确定时不会自动重试。",
    });
  }

  if (settings.isPending && !settings.data) return <LoadingPanel label="正在读取 MCP 配置…" />;
  if (settings.isError && !settings.data) {
    return (
      <ErrorPanel
        title="MCP 配置读取失败"
        message={apiErrorMessage(settings.error)}
        onRetry={() => void settings.refetch()}
      />
    );
  }
  if (!settings.data) return null;

  const data = settings.data;
  const servers = mcp?.servers ?? [];
  const connected = servers.filter((server) => mcp?.runtime[server.id]?.connected).length;

  return (
    <div className={styles.page}>
      <PageHeader
        code="04"
        title="MCP"
        description="管理外部工具 Server、运行状态与凭据；保存、删除、启停和测试均保留两段确认。"
        actions={
          <Button
            type="button"
            variant="secondary"
            onClick={() => void settings.refetch()}
            disabled={settings.isFetching}
          >
            {settings.isFetching ? <Spinner label="正在刷新" /> : null}
            刷新 MCP 状态
          </Button>
        }
      />

      {settings.isError && settings.data ? (
        <Alert tone="warning" title="自动刷新失败">
          当前显示上次成功读取的数据；{apiErrorMessage(settings.error)}
        </Alert>
      ) : null}
      {!data.write_enabled ? (
        <Alert tone="warning" title="写面当前关闭">
          MCP 配置可以查看，但保存、删除、启停与测试需要先启用 web 写面。
        </Alert>
      ) : null}
      {data.errors.length ? (
        <Alert tone="warning" title="部分设置读取不完整">
          {data.errors.join("；")}
        </Alert>
      ) : null}
      {mcp?.degraded ? (
        <Alert tone="warning" title="MCP 配置不可用">
          {mcp.error || "MCP 配置文件损坏或不可读，当前运行状态可能不完整。"}
        </Alert>
      ) : null}
      {error ? <Alert tone="danger" title="操作未完成">{error}</Alert> : null}
      {probe ? (
        <Alert tone={probe.tone === "success" ? "success" : "danger"} title={probe.tone === "success" ? "连接测试通过" : "连接测试失败"}>
          {probe.detail}
        </Alert>
      ) : null}

      <section className={styles.summary} aria-label="MCP 状态摘要">
        <div><span>Servers</span><strong>{servers.length}</strong></div>
        <div><span>已连接</span><strong>{connected}</strong></div>
        <div><span>配置生效</span><strong>{mcp?.effective === "boot" ? "重启" : "—"}</strong></div>
        <div><span>写面</span><strong>{data.write_enabled ? "开启" : "关闭"}</strong></div>
      </section>

      <section className={styles.section} aria-labelledby="mcp-servers-title">
        <div className={styles.sectionHeading}>
          <div>
            <span className="mono">MCP / SERVERS</span>
            <h2 id="mcp-servers-title">Server 列表</h2>
            <p>运行状态只读自当前进程；配置保存后需要重启，不会热切换连接。</p>
          </div>
          <Button
            type="button"
            variant="primary"
            onClick={() => openEditor(null)}
            disabled={!data.write_enabled || Boolean(busy)}
          >
            新增 MCP Server
          </Button>
        </div>

        {!mcp ? (
          <EmptyPanel title="MCP 状态不可用" message="设置响应未包含可用的 MCP 配置块。" />
        ) : mcp.degraded ? (
          <EmptyPanel title="MCP 配置不可用" message="当前无法读取可用配置；请先修复配置，再刷新或新增 Server。" />
        ) : servers.length === 0 ? (
          <EmptyPanel title="尚未配置 MCP Server" message="新增 HTTP、SSE 或 stdio Server 后，工具能力才会在重启后注册。" />
        ) : (
          <div className={styles.serverList}>
            {servers.map((server) => {
              const runtime = mcp.runtime[server.id];
              const state = runtime?.connected ? "已连接" : server.enabled ? "未连接" : "已停用";
              const target = server.transport === "stdio"
                ? [server.command, ...server.args].filter(Boolean).join(" ")
                : server.endpoint;
              return (
                <article key={server.id} className={styles.serverCard} aria-labelledby={`mcp-${server.id}`}>
                  <div className={styles.serverMain}>
                    <div className={styles.serverTitle}>
                      <span className={`${styles.stateBadge} ${runtime?.connected ? styles.stateReady : server.enabled ? styles.stateWarn : ""}`}>
                        {state}
                      </span>
                      <h3 id={`mcp-${server.id}`}>{server.name}</h3>
                      <code>{server.id}</code>
                    </div>
                    <p className={styles.target}>{target || "未设置目标"}</p>
                    {!server.enabled ? (
                      <p className={styles.target}>已停用：请先启用并重启后再测试连接。</p>
                    ) : null}
                    <dl className={styles.facts}>
                      <div><dt>传输</dt><dd>{server.transport}</dd></div>
                      <div><dt>配置</dt><dd>{server.enabled ? "启用" : "停用"}</dd></div>
                      <div><dt>token</dt><dd>{server.token_set ? "已设置" : "未设置"}</dd></div>
                      <div><dt>headers</dt><dd>{server.header_names.length} 个</dd></div>
                      <div><dt>env</dt><dd>{server.env_names.length} 个</dd></div>
                      <div>
                        <dt>运行能力</dt>
                        <dd>{runtime?.connected ? `tools ${runtime.tools} / resources ${runtime.resources} / prompts ${runtime.prompts}` : "—"}</dd>
                      </div>
                    </dl>
                  </div>
                  <div className={styles.actions}>
                    <Button
                      type="button"
                      variant="secondary"
                      aria-label={`编辑 ${server.name}`}
                      onClick={() => openEditor(server)}
                      disabled={!data.write_enabled || Boolean(busy)}
                    >
                      编辑
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      aria-label={`${server.enabled ? "停用" : "启用"} ${server.name}`}
                      onClick={() => toggleServer(server)}
                      disabled={!data.write_enabled || Boolean(busy)}
                    >
                      {server.enabled ? "停用" : "启用"}
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      aria-label={`测试 ${server.name}`}
                      title={!server.enabled ? "请先启用该 Server 并重启后再测试连接" : undefined}
                      onClick={() => testServer(server)}
                      disabled={!data.write_enabled || Boolean(busy) || !server.enabled}
                    >
                      测试
                    </Button>
                    <Button
                      type="button"
                      variant="danger"
                      aria-label={`删除 ${server.name}`}
                      onClick={() => deleteServer(server)}
                      disabled={!data.write_enabled || Boolean(busy)}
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

      <section className={styles.notes} aria-label="MCP 安全说明">
        <article>
          <span className="mono">CREDENTIALS</span>
          <h3>凭据边界</h3>
          <p>token、headers 与 env 值只写不回显。留空表示保留；清除必须单独勾选。更换 HTTP/SSE 端点时，后端会拒绝把旧凭据发往新端点。</p>
        </article>
        <article>
          <span className="mono">CONFIRMATION</span>
          <h3>确认与恢复</h3>
          <p>所有写动作与测试都使用单次 nonce 和两段确认。保存/删除前备份配置并审计，但没有 Web 恢复入口；不要反复发送结果不确定的请求。</p>
        </article>
      </section>

      {editor ? (
        <McpServerEditor
          key={`${editor.server?.id ?? "new"}:${editor.generation}`}
          server={editor.server}
          status={editor.server
            ? `打开时状态：配置 ${editor.server.enabled ? "启用" : "停用"} · 运行 ${editor.runtime?.connected ? "已连接" : editor.server.enabled ? "未连接" : "已停用"}`
            : "打开时状态：尚未保存"}
          stale={editorStale}
          busy={busy === "save" || busy === "confirm" || confirmation !== null}
          error={error}
          onClose={() => { if (busy !== "save" && busy !== "confirm" && confirmation === null) setEditor(null); }}
          onReload={reloadEditor}
          onSave={saveEditor}
        />
      ) : null}

      <ConfirmDialog
        open={confirmation !== null}
        title={confirmation?.meta.title ?? "确认 MCP 操作"}
        summary={confirmation?.meta.summary ?? ""}
        confirmLabel={confirmation?.meta.confirmLabel ?? "确认"}
        tone={confirmation?.meta.tone ?? "primary"}
        busy={busy === "confirm"}
        error=""
        warning={confirmation?.meta.warning}
        onCancel={() => { if (busy !== "confirm") setConfirmation(null); }}
        onConfirm={() => void confirmAction()}
      >
        {confirmation ? (
          <>
            <dl className={styles.preview}>
              {previewEntries(confirmation.result.preview).map(([key, value]) => (
                <div key={key}><dt>{key}</dt><dd>{value}</dd></div>
              ))}
            </dl>
            <p className={styles.expiry}>确认凭证 {confirmation.result.expires_in} 秒内有效；nonce 单次消费。</p>
          </>
        ) : null}
      </ConfirmDialog>

      <Modal
        open={stdioConsent !== null}
        title="允许测试 stdio Server？"
        eyebrow="MCP / STDIO OPT-IN"
        onClose={() => { if (!busy) setStdioConsent(null); }}
      >
        <div className={styles.consent}>
          <Alert tone="warning" title="这会启动本地进程">
            stdio 测试不是纯校验。后端将按 {stdioConsent?.command || "配置的 command"} 启动临时进程、连接并等待 ready，然后停止。
          </Alert>
          <p>只有确认 Server 来源可信且允许执行该命令后再继续。后续还会要求一次后端两段确认。</p>
          <div className={styles.consentActions}>
            <Button type="button" variant="ghost" onClick={() => setStdioConsent(null)} disabled={Boolean(busy)}>取消</Button>
            <Button type="button" variant="primary" onClick={approveStdioTest} disabled={Boolean(busy)}>允许并继续</Button>
          </div>
        </div>
      </Modal>
    </div>
  );
}
