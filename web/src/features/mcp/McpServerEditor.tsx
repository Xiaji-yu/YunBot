import { useMemo, useState, type FormEvent } from "react";
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { Drawer } from "../../components/Drawer";
import type { McpMutationInput, McpServer, McpServerInput, McpTransport } from "./types";
import { useUnsavedChangesGuard } from "../../lib/navigationGuard";
import styles from "./McpServerEditor.module.css";

interface Draft {
  id: string;
  name: string;
  transport: McpTransport;
  enabled: boolean;
  endpoint: string;
  token: string;
  clearToken: boolean;
  headersText: string;
  clearHeaders: boolean;
  command: string;
  argsText: string;
  envText: string;
  clearEnv: boolean;
  cwd: string;
  rootsText: string;
  connectTimeout: string;
  readTimeout: string;
  reconnectInitial: string;
  reconnectMax: string;
  samplingEnabled: boolean;
  elicitationEnabled: boolean;
}

function initialDraft(server: McpServer | null): Draft {
  return {
    id: server?.id ?? "",
    name: server?.name ?? "",
    transport: server?.transport ?? "http",
    enabled: server?.enabled ?? true,
    endpoint: server?.endpoint ?? "",
    token: "",
    clearToken: false,
    headersText: "",
    clearHeaders: false,
    command: server?.command ?? "",
    argsText: JSON.stringify(server?.args ?? []),
    envText: "",
    clearEnv: false,
    cwd: server?.cwd ?? "",
    rootsText: server?.allowed_roots.join("\n") ?? "",
    connectTimeout: String(server?.connect_timeout ?? 10),
    readTimeout: String(server?.read_timeout ?? 120),
    reconnectInitial: String(server?.reconnect_initial ?? 1),
    reconnectMax: String(server?.reconnect_max ?? 60),
    samplingEnabled: server?.sampling_enabled ?? true,
    elicitationEnabled: server?.elicitation_enabled ?? true,
  };
}

function lines(value: string): string[] {
  return value.split("\n").map((line) => line.trim()).filter(Boolean);
}

function parseStringArray(value: string, label: string): string[] {
  const text = value.trim();
  if (!text) return [];
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    throw new Error(`${label} 必须是 JSON 字符串数组。`);
  }
  if (!Array.isArray(parsed) || parsed.some((entry) => typeof entry !== "string")) {
    throw new Error(`${label} 必须是 JSON 字符串数组。`);
  }
  return parsed as string[];
}

function parseStringMap(value: string, label: string): Record<string, string> | undefined {
  const text = value.trim();
  if (!text) return undefined;
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    throw new Error(`${label} 必须是 JSON 对象。`);
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error(`${label} 必须是 JSON 对象。`);
  }
  const result: Record<string, string> = {};
  for (const [key, entry] of Object.entries(parsed)) {
    if (!key || typeof entry !== "string") {
      throw new Error(`${label} 的键必须非空，值必须是字符串。`);
    }
    result[key] = entry;
  }
  return result;
}

const SENSITIVE_HEADER_NAMES = new Set([
  "authorization",
  "proxy-authorization",
  "x-api-key",
  "api-key",
  "apikey",
  "cookie",
  "set-cookie",
  "x-auth-token",
  "x-access-token",
  "x-session-token",
  "x-secret-key",
  "x-amz-security-token",
  "x-amz-signature",
  "x-goog-api-key",
  "x-api-token",
  "x-token",
  "x-auth",
  "x-access-key",
  "x-key",
  "x-signature",
  "x-functions-key",
  "x-csrf-token",
  "x-xsrf-token",
  "authentication",
]);

function sensitiveHeader(name: string): boolean {
  const lowered = name.toLowerCase();
  const normalized = lowered.replace(/[^a-z0-9]/g, "");
  return SENSITIVE_HEADER_NAMES.has(lowered) ||
    ["token", "secret", "password", "passwd", "apikey", "authorization", "cookie", "auth", "key", "signature", "credential"]
      .some((suffix) => normalized.endsWith(suffix));
}

function numberInRange(value: string, label: string, min: number, max: number): number {
  const parsed = Number(value);
  if (!Number.isFinite(parsed) || parsed < min || parsed > max) {
    throw new Error(`${label} 必须在 ${min}–${max} 之间。`);
  }
  return parsed;
}

function validateEndpoint(value: string): string {
  const endpoint = value.trim();
  let parsed: URL;
  try {
    parsed = new URL(endpoint);
  } catch {
    throw new Error("HTTP/SSE 端点必须是完整的 http/https URL。");
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    throw new Error("HTTP/SSE 端点必须是完整的 http/https URL。");
  }
  if (!parsed.hostname || parsed.username || parsed.password || parsed.search || parsed.hash) {
    throw new Error("端点不得包含凭据、查询串或片段。");
  }
  return endpoint;
}

export function McpServerEditor({
  server,
  status,
  stale,
  busy,
  error,
  onClose,
  onReload,
  onSave,
}: {
  server: McpServer | null;
  status: string;
  stale: boolean;
  busy: boolean;
  error: string;
  onClose: () => void;
  onReload: () => void;
  onSave: (input: McpMutationInput) => void;
}) {
  const initial = useMemo(() => initialDraft(server), [server]);
  const [draft, setDraft] = useState<Draft>(initial);
  const [validation, setValidation] = useState("");
  const [discardOpen, setDiscardOpen] = useState(false);
  const dirty = JSON.stringify(draft) !== JSON.stringify(initial);

  useUnsavedChangesGuard(dirty);

  function update<K extends keyof Draft>(key: K, value: Draft[K]) {
    setDraft((current) => ({ ...current, [key]: value }));
    setValidation("");
  }

  function requestClose() {
    if (busy) return;
    if (dirty) setDiscardOpen(true);
    else onClose();
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || stale) return;
    setValidation("");
    try {
      const id = draft.id.trim();
      const name = draft.name.trim();
      if (!/^[a-z0-9][a-z0-9_-]{0,31}$/.test(id)) {
        throw new Error("ID 只能使用小写字母、数字、_ 和 -，且最长 32 位。");
      }
      if (!name || Array.from(name).length > 120) {
        throw new Error("展示名不能为空且最长 120 字。");
      }
      if (draft.clearToken && draft.token) {
        throw new Error("不能同时填写新 token 并选择清除 token。");
      }
      if (draft.clearHeaders && draft.headersText.trim()) {
        throw new Error("不能同时填写 headers 并选择清除全部 headers。");
      }
      if (draft.clearEnv && draft.envText.trim()) {
        throw new Error("不能同时填写 env 并选择清除全部 env。");
      }

      const headers = draft.clearHeaders ? undefined : parseStringMap(draft.headersText, "headers");
      const env = draft.clearEnv ? undefined : parseStringMap(draft.envText, "env");
      const endpointChanged = Boolean(
        server &&
        (draft.transport === "http" || draft.transport === "sse") &&
        draft.endpoint.trim() !== server.endpoint,
      );
      if (endpointChanged && server) {
        const missingChannels: string[] = [];
        if (server.token_set && !draft.token.trim() && !draft.clearToken) {
          missingChannels.push("token");
        }
        if (server.header_names.length > 0 && !draft.clearHeaders) {
          const replacements = new Map(
            Object.entries(headers ?? {}).map(([key, value]) => [key.toLowerCase(), value.trim()]),
          );
          const missingHeaders = server.header_names.filter((name) => !replacements.get(name.toLowerCase()));
          if (missingHeaders.length > 0) {
            const sensitiveMissing = missingHeaders.filter(sensitiveHeader);
            const otherMissing = missingHeaders.filter((name) => !sensitiveHeader(name));
            if (sensitiveMissing.length > 0) {
              missingChannels.push(`敏感 header（${sensitiveMissing.join("、")}）`);
            }
            if (otherMissing.length > 0) {
              missingChannels.push(`header（${otherMissing.join("、")}）`);
            }
          }
        }
        if (server.env_names.length > 0 && !draft.clearEnv) {
          const envReplacements = env ?? {};
          const missingEnv = server.env_names.filter((name) => {
            const replacement = envReplacements[name];
            return typeof replacement !== "string" || !replacement.trim();
          });
          if (missingEnv.length > 0) {
            missingChannels.push(`env（${missingEnv.join("、")}）`);
          }
        }
        if (missingChannels.length > 0) {
          throw new Error(`更换端点时，${missingChannels.join("、")}必须填写新值或显式清除，避免旧 secret 发往新端点。`);
        }
      }

      const input: McpServerInput = {
        id,
        name,
        transport: draft.transport,
        enabled: draft.enabled,
        allowed_roots: lines(draft.rootsText),
        connect_timeout: numberInRange(draft.connectTimeout, "连接超时", 0.1, 120),
        read_timeout: numberInRange(draft.readTimeout, "读取超时", 0.1, 3600),
        reconnect_initial: numberInRange(draft.reconnectInitial, "重连初始退避", 0.1, 60),
        reconnect_max: numberInRange(draft.reconnectMax, "重连最大退避", 1, 3600),
        sampling_enabled: draft.samplingEnabled,
        elicitation_enabled: draft.elicitationEnabled,
      };
      if (draft.transport === "stdio") {
        if (!draft.command.trim()) throw new Error("stdio 传输需要 command。");
        input.command = draft.command.trim();
        input.args = parseStringArray(draft.argsText, "stdio args");
        input.cwd = draft.cwd.trim();
      } else {
        input.url = validateEndpoint(draft.endpoint);
      }
      if (draft.token.trim()) input.token = draft.token.trim();
      if (headers) input.headers = headers;
      if (env) input.env = env;

      const payload: McpMutationInput = {
        action: "save",
        expected_exists: server !== null,
        expected_rev: server?.revision ?? null,
        server: input,
      };
      if (draft.clearToken) payload.clear_token = true;
      if (draft.clearHeaders) payload.clear_headers = true;
      if (draft.clearEnv) payload.clear_env = true;
      onSave(payload);
    } catch (cause) {
      setValidation(cause instanceof Error ? cause.message : "表单校验失败。");
    }
  }

  const message = validation || error;
  const httpTransport = draft.transport !== "stdio";
  const transportChanged = Boolean(server && server.transport !== draft.transport);

  return (
    <>
      <Drawer
        open
        size="wide"
        eyebrow="MCP / SERVER"
        title={server ? `编辑 MCP Server · ${server.name}` : "新增 MCP Server"}
        closeLabel="关闭 MCP Server 编辑器"
        busy={busy}
        onClose={requestClose}
      >
        <form className={styles.form} onSubmit={submit}>
          <div className={styles.notice}>
            <strong>{server ? `当前凭据状态：token ${server.token_set ? "已设置" : "未设置"}` : "新 Server 尚未保存凭据"}</strong>
            <p>{status}</p>
            {transportChanged ? (
              <p>切换传输类型会清理旧传输类型的专属配置与凭据（旧凭据将被删除）；确认预览会展示落盘后的归一化结果。</p>
            ) : (
              <p>token、headers 与 env 值只写不回显。留空表示保留已存值；清除必须单独勾选。更换端点时，所有已存非空 header、token 与 env 都必须重新填写或显式清除。</p>
            )}
            {server?.header_names.length ? <p>现有 header 名：{server.header_names.join(", ")}</p> : null}
            {server?.env_names.length ? <p>现有 env 名：{server.env_names.join(", ")}</p> : null}
          </div>
          {stale ? (
            <Alert tone="warning" title="配置已更新">
              当前编辑器基于打开时快照，轮询已读到新配置。请重新加载最新配置后再保存。
              <div className={styles.actions}>
                <Button type="button" variant="secondary" onClick={onReload} disabled={busy}>重新加载最新配置</Button>
              </div>
            </Alert>
          ) : null}
          {message ? <Alert tone="danger" title="无法保存">{message}</Alert> : null}

          <fieldset className={styles.fieldset} disabled={busy || stale}>
            <legend>基本信息</legend>
            <div className={styles.grid}>
              <label className={styles.field}>
                <span>ID</span>
                <input
                  value={draft.id}
                  onChange={(event) => update("id", event.target.value)}
                  readOnly={server !== null}
                  autoComplete="off"
                  spellCheck={false}
                  required
                />
              </label>
              <label className={styles.field}>
                <span>展示名</span>
                <input
                  value={draft.name}
                  onChange={(event) => update("name", event.target.value)}
                  autoComplete="off"
                  required
                />
              </label>
            </div>
            <label className={styles.field}>
              <span>传输</span>
              <select
                value={draft.transport}
                onChange={(event) => update("transport", event.target.value as McpTransport)}
              >
                <option value="http">Streamable HTTP</option>
                <option value="sse">SSE</option>
                <option value="stdio">stdio</option>
              </select>
            </label>
            <label className={styles.check}>
              <input
                type="checkbox"
                checked={draft.enabled}
                onChange={(event) => update("enabled", event.target.checked)}
              />
              <span>启用此 Server</span>
            </label>
          </fieldset>

          {httpTransport ? (
            <fieldset className={styles.fieldset} disabled={busy || stale}>
              <legend>HTTP / SSE</legend>
              <label className={styles.field}>
                <span>HTTP / SSE 端点</span>
                <input
                  value={draft.endpoint}
                  onChange={(event) => update("endpoint", event.target.value)}
                  placeholder="https://example.com/mcp"
                  autoComplete="off"
                  spellCheck={false}
                  required
                />
              </label>
              <label className={styles.field}>
                <span>新 Bearer token</span>
                <input
                  type="password"
                  value={draft.token}
                  onChange={(event) => update("token", event.target.value)}
                  placeholder={server?.token_set ? "已设置；留空 = 保持不变" : "只写不回显；也可填 env:NAME"}
                  autoComplete="new-password"
                />
              </label>
              <label className={styles.check}>
                <input
                  type="checkbox"
                  checked={draft.clearToken}
                  onChange={(event) => update("clearToken", event.target.checked)}
                />
                <span>清除已设置 token</span>
              </label>
              <label className={styles.field}>
                <span>自定义 headers（JSON）</span>
                <textarea
                  value={draft.headersText}
                  onChange={(event) => update("headersText", event.target.value)}
                  rows={4}
                  placeholder={'留空 = 保持不变；值支持 env:NAME'}
                  spellCheck={false}
                />
              </label>
              <label className={styles.check}>
                <input
                  type="checkbox"
                  checked={draft.clearHeaders}
                  onChange={(event) => update("clearHeaders", event.target.checked)}
                />
                <span>清除全部 headers</span>
              </label>
              <label className={styles.field}>
                <span>env（JSON）</span>
                <textarea
                  value={draft.envText}
                  onChange={(event) => update("envText", event.target.value)}
                  rows={4}
                  placeholder={'旧配置遗留 env：填写替换值或勾选清除；值支持 env:NAME'}
                  spellCheck={false}
                />
              </label>
              <label className={styles.check}>
                <input
                  type="checkbox"
                  checked={draft.clearEnv}
                  onChange={(event) => update("clearEnv", event.target.checked)}
                />
                <span>清除全部 env</span>
              </label>
            </fieldset>
          ) : (
            <fieldset className={styles.fieldset} disabled={busy || stale}>
              <legend>stdio</legend>
              <label className={styles.field}>
                <span>stdio command</span>
                <input
                  value={draft.command}
                  onChange={(event) => update("command", event.target.value)}
                  autoComplete="off"
                  spellCheck={false}
                  required
                />
              </label>
              <label className={styles.field}>
                <span>stdio args（JSON 字符串数组）</span>
                <textarea
                  value={draft.argsText}
                  onChange={(event) => update("argsText", event.target.value)}
                  rows={4}
                  placeholder={'["--flag", "", "two words"]'}
                  spellCheck={false}
                />
              </label>
              <label className={styles.field}>
                <span>stdio env（JSON）</span>
                <textarea
                  value={draft.envText}
                  onChange={(event) => update("envText", event.target.value)}
                  rows={4}
                  placeholder={'留空 = 保持不变；值支持 env:NAME'}
                  spellCheck={false}
                />
              </label>
              <label className={styles.check}>
                <input
                  type="checkbox"
                  checked={draft.clearEnv}
                  onChange={(event) => update("clearEnv", event.target.checked)}
                />
                <span>清除全部 env</span>
              </label>
              <label className={styles.field}>
                <span>stdio cwd（可选）</span>
                <input
                  value={draft.cwd}
                  onChange={(event) => update("cwd", event.target.value)}
                  autoComplete="off"
                  spellCheck={false}
                />
              </label>
            </fieldset>
          )}

          <fieldset className={styles.fieldset} disabled={busy || stale}>
            <legend>超时、重连与能力</legend>
            <label className={styles.field}>
              <span>允许 roots（每行一个）</span>
              <textarea
                value={draft.rootsText}
                onChange={(event) => update("rootsText", event.target.value)}
                rows={3}
                spellCheck={false}
              />
            </label>
            <div className={styles.grid}>
              <label className={styles.field}>
                <span>连接超时（秒）</span>
                <input
                  type="number"
                  step="0.1"
                  min="0.1"
                  max="120"
                  value={draft.connectTimeout}
                  onChange={(event) => update("connectTimeout", event.target.value)}
                />
              </label>
              <label className={styles.field}>
                <span>读取超时（秒）</span>
                <input
                  type="number"
                  step="0.1"
                  min="0.1"
                  max="3600"
                  value={draft.readTimeout}
                  onChange={(event) => update("readTimeout", event.target.value)}
                />
              </label>
              <label className={styles.field}>
                <span>重连初始退避（秒）</span>
                <input
                  type="number"
                  step="0.1"
                  min="0.1"
                  max="60"
                  value={draft.reconnectInitial}
                  onChange={(event) => update("reconnectInitial", event.target.value)}
                />
              </label>
              <label className={styles.field}>
                <span>重连最大退避（秒）</span>
                <input
                  type="number"
                  step="0.1"
                  min="1"
                  max="3600"
                  value={draft.reconnectMax}
                  onChange={(event) => update("reconnectMax", event.target.value)}
                />
              </label>
            </div>
            <label className={styles.check}>
              <input
                type="checkbox"
                checked={draft.samplingEnabled}
                onChange={(event) => update("samplingEnabled", event.target.checked)}
              />
              <span>允许 sampling</span>
            </label>
            <label className={styles.check}>
              <input
                type="checkbox"
                checked={draft.elicitationEnabled}
                onChange={(event) => update("elicitationEnabled", event.target.checked)}
              />
              <span>允许 elicitation</span>
            </label>
          </fieldset>

          <div className={styles.actions}>
            <Button type="button" variant="ghost" onClick={requestClose} disabled={busy || stale}>取消</Button>
            <Button type="submit" variant="primary" disabled={busy || stale || !dirty}>
              {busy ? "正在保存…" : "检查并保存"}
            </Button>
          </div>
        </form>
      </Drawer>
      <ConfirmDialog
        open={discardOpen}
        title="放弃未保存修改？"
        summary="MCP Server 表单仍有未保存内容，关闭后不会写入服务端。"
        confirmLabel="放弃修改"
        tone="danger"
        onCancel={() => { if (!busy) setDiscardOpen(false); }}
        onConfirm={() => { if (!busy) onClose(); }}
      >
        <p className={styles.confirmText}>secret 输入不会写入浏览器存储；关闭编辑器后会从组件状态移除。</p>
      </ConfirmDialog>
    </>
  );
}
