import { useEffect, useState, type FormEvent } from "react";
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { Drawer } from "../../components/Drawer";
import type { LlmProviderInput, SearchProviderInput } from "../../lib/api/providers";
import type { LlmProvider, SearchProvider } from "../../lib/api/types";
import styles from "./ProviderEditor.module.css";

export type ProviderEditorState =
  | { mode: "llm"; provider: LlmProvider | null }
  | { mode: "search"; provider: SearchProvider | null };

export function ProviderEditor({
  state,
  protocols,
  formats,
  busy,
  error,
  onClose,
  onSave,
}: {
  state: ProviderEditorState;
  protocols: Array<{ value: string; label: string }>;
  formats: Array<{ value: string; label: string }>;
  busy: boolean;
  error: string;
  onClose: () => void;
  onSave: (input: LlmProviderInput | SearchProviderInput) => void;
}) {
  const initial = state.provider;
  const llmProvider = state.mode === "llm" ? state.provider : null;
  const searchProvider = state.mode === "search" ? state.provider : null;
  const [name, setName] = useState(initial?.name ?? "");
  const [endpoint, setEndpoint] = useState(initial?.endpoint ?? "");
  const [enabled, setEnabled] = useState(initial?.enabled ?? true);
  const [apiKey, setApiKey] = useState("");
  const [clearKey, setClearKey] = useState(false);
  const [protocol, setProtocol] = useState(
    state.mode === "llm" ? llmProvider?.protocol ?? protocols[0]?.value ?? "" : "",
  );
  const [format, setFormat] = useState(
    state.mode === "search" ? searchProvider?.format ?? formats[0]?.value ?? "" : "",
  );
  const [model, setModel] = useState(state.mode === "llm" ? llmProvider?.model ?? "" : "");
  const [temperature, setTemperature] = useState(
    state.mode === "llm" ? String(llmProvider?.temperature ?? 0.7) : "",
  );
  const [maxTokens, setMaxTokens] = useState(
    state.mode === "llm" ? String(llmProvider?.max_tokens ?? 4096) : "",
  );
  const [validation, setValidation] = useState("");
  const [discardOpen, setDiscardOpen] = useState(false);

  const endpointChanged = Boolean(
    initial && endpoint.trim().replace(/\/+$/, "") !== initial.endpoint.replace(/\/+$/, ""),
  );
  const protocolChanged = state.mode === "llm" && Boolean(llmProvider && protocol !== llmProvider.protocol);
  const formatChanged = state.mode === "search" && Boolean(searchProvider && format !== searchProvider.format);
  const keyRequired = Boolean(
    initial && (endpointChanged || protocolChanged || formatChanged) && !apiKey && !clearKey,
  );
  const dirty =
    name !== (initial?.name ?? "") ||
    endpoint !== (initial?.endpoint ?? "") ||
    enabled !== (initial?.enabled ?? true) ||
    apiKey !== "" ||
    clearKey ||
    (state.mode === "llm" &&
      (protocol !== (llmProvider?.protocol ?? protocols[0]?.value ?? "") ||
        model !== (llmProvider?.model ?? "") ||
        temperature !== String(llmProvider?.temperature ?? 0.7) ||
        maxTokens !== String(llmProvider?.max_tokens ?? 4096))) ||
    (state.mode === "search" && format !== (searchProvider?.format ?? formats[0]?.value ?? ""));

  useEffect(() => {
    if (!dirty) return;
    const onBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [dirty]);

  function requestClose() {
    if (busy) return;
    if (dirty) setDiscardOpen(true);
    else onClose();
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setValidation("");
    if (!name.trim() || !endpoint.trim()) {
      setValidation("名称和端点不能为空。");
      return;
    }
    if (keyRequired) {
      setValidation("更改端点或协议/格式时，请填写新 API key，或明确选择清除旧 key。");
      return;
    }
    if (state.mode === "llm") {
      if (!model.trim() || !protocol) {
        setValidation("协议和模型不能为空。");
        return;
      }
      const temp = Number(temperature);
      const tokens = Number(maxTokens);
      if (!Number.isFinite(temp) || !Number.isInteger(tokens) || tokens <= 0) {
        setValidation("温度必须是数字，最大 token 必须是正整数。");
        return;
      }
      const provider: Partial<LlmProvider> & { api_key?: string } = {
        name: name.trim(),
        protocol,
        endpoint: endpoint.trim(),
        model: model.trim(),
        enabled,
        temperature: temp,
        max_tokens: tokens,
      };
      if (initial) provider.id = initial.id;
      if (apiKey) provider.api_key = apiKey;
      onSave({ action: "save", provider, clear_key: clearKey });
      return;
    }
    if (!format) {
      setValidation("搜索格式不能为空。");
      return;
    }
    const provider: Partial<SearchProvider> & { api_key?: string } = {
      name: name.trim(),
      format,
      endpoint: endpoint.trim(),
      enabled,
    };
    if (initial) provider.id = initial.id;
    if (apiKey) provider.api_key = apiKey;
    onSave({ action: "save", provider, clear_key: clearKey });
  }

  const message = validation || error;

  return (
    <>
      <Drawer
        open
        title={state.mode === "llm" ? (initial ? "编辑 LLM Provider" : "新增 LLM Provider") : initial ? "编辑搜索源" : "新增搜索源"}
        eyebrow={state.mode === "llm" ? "MODEL / PROVIDER" : "SEARCH / PROVIDER"}
        closeLabel="关闭 Provider 编辑器"
        size="wide"
        onClose={requestClose}
      >
        <form className={styles.form} onSubmit={submit}>
          <div className={styles.notice}>
            <strong>{initial ? `当前密钥状态：${initial.key_set ? "已设置" : "未设置"}` : "新 Provider 尚未保存密钥"}</strong>
            <p>API key 只写入服务端，不会回显。留空表示沿用已存密钥。</p>
          </div>
          {message ? <Alert tone="danger" title="无法保存">{message}</Alert> : null}
          {keyRequired ? (
            <Alert tone="warning" title="需要重新确认密钥">
              端点或协议/格式已变化。为避免把旧 key 发往新端点，请填写新 key 或选择清除旧 key。
            </Alert>
          ) : null}

          <label className={styles.field}>
            <span>名称</span>
            <input value={name} onChange={(event) => setName(event.target.value)} autoComplete="off" required />
          </label>

          {llmProvider !== null || state.mode === "llm" ? (
            <>
              <label className={styles.field}>
                <span>协议</span>
                <select value={protocol} onChange={(event) => setProtocol(event.target.value)}>
                  {protocols.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
                </select>
              </label>
              <label className={styles.field}>
                <span>模型</span>
                <input value={model} onChange={(event) => setModel(event.target.value)} autoComplete="off" required />
              </label>
              <div className={styles.grid}>
                <label className={styles.field}>
                  <span>温度</span>
                  <input type="number" step="0.1" value={temperature} onChange={(event) => setTemperature(event.target.value)} />
                </label>
                <label className={styles.field}>
                  <span>最大 token</span>
                  <input type="number" step="1" min="1" value={maxTokens} onChange={(event) => setMaxTokens(event.target.value)} />
                </label>
              </div>
            </>
          ) : (
            <label className={styles.field}>
              <span>搜索格式</span>
              <select value={format} onChange={(event) => setFormat(event.target.value)}>
                {formats.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
              </select>
            </label>
          )}

          <label className={styles.field}>
            <span>端点</span>
            <input value={endpoint} onChange={(event) => setEndpoint(event.target.value)} autoComplete="off" required />
          </label>

          <label className={styles.field}>
            <span>新 API key</span>
            <input type="password" value={apiKey} onChange={(event) => setApiKey(event.target.value)} autoComplete="new-password" />
            <small>仅在本轮请求中使用；保存成功后立即从组件状态清除。</small>
          </label>

          <label className={styles.check}>
            <input type="checkbox" checked={clearKey} onChange={(event) => setClearKey(event.target.checked)} />
            <span>清除已存密钥</span>
          </label>
          <label className={styles.check}>
            <input type="checkbox" checked={enabled} onChange={(event) => setEnabled(event.target.checked)} />
            <span>启用此 Provider</span>
          </label>

          <div className={styles.actions}>
            <Button variant="ghost" onClick={requestClose} disabled={busy}>取消</Button>
            <Button type="submit" variant="primary" disabled={busy || !dirty}>
              {busy ? "正在保存…" : "检查并保存"}
            </Button>
          </div>
        </form>
      </Drawer>
      <ConfirmDialog
        open={discardOpen}
        title="放弃未保存修改？"
        summary="Provider 表单仍有未保存内容，关闭后不会写入服务端。"
        confirmLabel="放弃修改"
        tone="danger"
        onCancel={() => setDiscardOpen(false)}
        onConfirm={onClose}
      />
    </>
  );
}
