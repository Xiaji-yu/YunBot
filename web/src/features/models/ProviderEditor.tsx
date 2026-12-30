import { useState, type FormEvent } from "react";
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { Drawer } from "../../components/Drawer";
import { Spinner } from "../../components/Spinner";
import type { LlmProviderInput, SearchProviderInput } from "../../lib/api/providers";
import { apiErrorMessage } from "../../lib/api/settings";
import type {
  LlmProvider,
  ProviderModelsResult,
  SearchProvider,
} from "../../lib/api/types";
import { useUnsavedChangesGuard } from "../../lib/navigationGuard";
import styles from "./ProviderEditor.module.css";

export type ProviderEditorState =
  | { mode: "llm"; provider: LlmProvider | null }
  | { mode: "search"; provider: SearchProvider | null };

function nullableNumberText(value: number | null | undefined): string {
  return value === null || value === undefined ? "" : String(value);
}

export function ProviderEditor({
  state,
  protocols,
  formats,
  busy,
  stale,
  error,
  onClose,
  onSave,
  onFetchModels,
}: {
  state: ProviderEditorState;
  protocols: Array<{ value: string; label: string }>;
  formats: Array<{ value: string; label: string; default_endpoint: string }>;
  busy: boolean;
  stale: boolean;
  error: string;
  onClose: () => void;
  onSave: (input: LlmProviderInput | SearchProviderInput) => void;
  onFetchModels: (
    provider: Partial<LlmProvider> & { api_key?: string },
  ) => Promise<ProviderModelsResult>;
}) {
  const initial = state.provider;
  const isLlm = state.mode === "llm";
  const llmProvider = isLlm ? state.provider : null;
  const searchProvider = state.mode === "search" ? state.provider : null;
  const initialTemperature = isLlm ? nullableNumberText(llmProvider?.temperature) : "";
  const initialMaxTokens = isLlm ? nullableNumberText(llmProvider?.max_tokens) : "";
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
  const [temperature, setTemperature] = useState(initialTemperature);
  const [maxTokens, setMaxTokens] = useState(initialMaxTokens);
  const [validation, setValidation] = useState("");
  const [discardOpen, setDiscardOpen] = useState(false);
  const [modelOptions, setModelOptions] = useState<string[]>([]);
  const [modelsLoading, setModelsLoading] = useState(false);
  const [modelsNotice, setModelsNotice] = useState("");
  const [modelsError, setModelsError] = useState("");
  const selectedFormat = formats.find((item) => item.value === format);

  const endpointChanged = Boolean(
    initial && endpoint.trim().replace(/\/+$/, "") !== initial.endpoint.replace(/\/+$/, ""),
  );
  const protocolChanged = isLlm && Boolean(llmProvider && protocol !== llmProvider.protocol);
  const formatChanged = state.mode === "search" && Boolean(searchProvider && format !== searchProvider.format);
  const llmKeyRequired = Boolean(
    isLlm && initial && (endpointChanged || protocolChanged) && !apiKey.trim() && !clearKey,
  );
  const searchKeyRequired = Boolean(
    state.mode === "search" &&
      (!initial || !initial.key_set || endpointChanged || formatChanged) &&
      !apiKey.trim(),
  );
  const keyRequired = llmKeyRequired || searchKeyRequired;
  const dirty =
    name !== (initial?.name ?? "") ||
    endpoint !== (initial?.endpoint ?? "") ||
    enabled !== (initial?.enabled ?? true) ||
    apiKey !== "" ||
    clearKey ||
    (isLlm &&
      (protocol !== (llmProvider?.protocol ?? protocols[0]?.value ?? "") ||
        model !== (llmProvider?.model ?? "") ||
        temperature !== initialTemperature ||
        maxTokens !== initialMaxTokens)) ||
    (state.mode === "search" && format !== (searchProvider?.format ?? formats[0]?.value ?? ""));

  useUnsavedChangesGuard(dirty);

  function requestClose() {
    if (busy) return;
    if (dirty) setDiscardOpen(true);
    else onClose();
  }

  function changeApiKey(value: string) {
    setApiKey(value);
    // M49：输入新 key 与「清除旧 key」互斥
    if (value) setClearKey(false);
  }

  function changeClearKey(checked: boolean) {
    setClearKey(checked);
    if (checked) setApiKey("");
  }

  function changeProtocol(value: string) {
    setProtocol(value);
    setModelOptions([]);
    setModelsNotice("");
    setModelsError("");
  }

  function changeEndpoint(value: string) {
    setEndpoint(value);
    setModelOptions([]);
    setModelsNotice("");
    setModelsError("");
  }

  async function fetchModels() {
    if (busy || stale || modelsLoading) return;
    setModelsNotice("");
    setModelsError("");
    if (!endpoint.trim()) {
      setModelsError("请先填写端点再获取模型 ID。");
      return;
    }
    if (!protocol) {
      setModelsError("请先选择协议。");
      return;
    }
    if (clearKey && !apiKey.trim()) {
      setModelsError("已选择清除旧密钥，请先填写新 API key 再获取模型 ID。");
      return;
    }
    const provider: Partial<LlmProvider> & { api_key?: string } = {
      protocol,
      endpoint: endpoint.trim(),
    };
    if (initial) provider.id = initial.id;
    if (apiKey) provider.api_key = apiKey;
    setModelsLoading(true);
    try {
      const result = await onFetchModels(provider);
      setModelOptions(result.models);
      if (!result.ok) {
        setModelsError(result.detail || "获取模型 ID 失败。");
      } else if (!result.models.length) {
        setModelsError(result.detail || "没有返回可用模型。");
      } else {
        setModelsNotice(`已获取 ${result.models.length} 个模型 ID，点击单选即可填入。`);
      }
    } catch (cause) {
      setModelOptions([]);
      setModelsError(apiErrorMessage(cause));
    } finally {
      setModelsLoading(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || stale) return;
    setValidation("");
    if (!name.trim()) {
      setValidation("名称不能为空。");
      return;
    }
    if (isLlm && !endpoint.trim()) {
      setValidation("LLM Provider 端点不能为空。");
      return;
    }
    if (keyRequired) {
      if (state.mode === "search") {
        setValidation("搜索源尚无已存密钥，或端点/格式已变化，请填写新 API key。");
      } else {
        setValidation("更改端点或协议时，请填写新 API key，或明确选择清除旧 key。");
      }
      return;
    }
    if (state.mode === "llm") {
      if (!model.trim() || !protocol) {
        setValidation("协议和模型不能为空。");
        return;
      }
      const temperatureText = temperature.trim();
      const maxTokensText = maxTokens.trim();
      const tempValue = temperatureText === "" ? null : Number(temperatureText);
      const tokensValue = maxTokensText === "" ? null : Number(maxTokensText);
      if (
        tempValue !== null &&
        (!Number.isFinite(tempValue) || tempValue < 0 || tempValue > 2)
      ) {
        setValidation("温度必须是 0~2 之间的数字，留空表示继承默认。");
        return;
      }
      if (
        tokensValue !== null &&
        (!Number.isInteger(tokensValue) || tokensValue <= 0)
      ) {
        setValidation("最大 token 必须是正整数，留空表示继承默认。");
        return;
      }
      const provider: Partial<LlmProvider> & { api_key?: string } = {
        name: name.trim(),
        protocol,
        endpoint: endpoint.trim(),
        model: model.trim(),
        enabled,
      };
      if (initial) provider.id = initial.id;
      // M47：只有用户实际改动时才提交可空字段，避免把 null/旧值物化。
      if (temperatureText !== initialTemperature) provider.temperature = tempValue;
      if (maxTokensText !== initialMaxTokens) provider.max_tokens = tokensValue;
      if (apiKey) provider.api_key = apiKey;
      onSave({
        action: "save",
        provider,
        expected_rev: initial?.revision,
        clear_key: clearKey,
      });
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
    onSave({
      action: "save",
      provider,
      expected_rev: initial?.revision,
      // M49：搜索源不支持 clear_key（后端要求必须保留 key）
      clear_key: false,
    });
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
        busy={busy}
        onClose={requestClose}
      >
        <form className={styles.form} onSubmit={submit}>
          <div className={styles.notice}>
            <strong>{initial ? `当前密钥状态：${initial.key_set ? "已设置" : "未设置"}` : "新 Provider 尚未保存密钥"}</strong>
            <p>API key 只写入服务端，不会回显。{state.mode === "search" ? "搜索源必须配置 API key。" : "留空表示沿用已存密钥。"}</p>
          </div>
          {stale ? (
            <Alert tone="warning" title="配置已更新">
              当前编辑器基于打开时的版本，轮询已读到新配置。请关闭编辑器并重新打开最新配置后再保存。
            </Alert>
          ) : null}
          {message ? <Alert tone="danger" title="无法保存">{message}</Alert> : null}
          {keyRequired ? (
            <Alert tone="warning" title="需要重新确认密钥">
              端点或协议/格式已变化。为避免把旧 key 发往新端点，请填写新 key{isLlm ? "或选择清除旧 key" : ""}。
            </Alert>
          ) : null}

          <label className={styles.field}>
            <span>名称</span>
            <input value={name} onChange={(event) => setName(event.target.value)} autoComplete="off" required disabled={busy || stale} />
          </label>

          {isLlm ? (
            <label className={styles.field}>
              <span>协议</span>
              <select value={protocol} onChange={(event) => changeProtocol(event.target.value)} disabled={busy || stale}>
                {protocols.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
              </select>
            </label>
          ) : (
            <label className={styles.field}>
              <span>搜索格式</span>
              <select value={format} onChange={(event) => setFormat(event.target.value)} disabled={busy || stale}>
                {formats.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
              </select>
            </label>
          )}

          <label className={styles.field}>
            <span>{isLlm ? "端点" : "端点（可选）"}</span>
            <input
              value={endpoint}
              onChange={(event) => changeEndpoint(event.target.value)}
              autoComplete="off"
              required={isLlm}
              disabled={busy || stale}
            />
            {!isLlm ? (
              <small>
                {`留空使用所选格式的默认端点${selectedFormat?.default_endpoint ? `：${selectedFormat.default_endpoint}` : ""}。`}
              </small>
            ) : null}
          </label>

          <label className={styles.field}>
            <span>新 API key</span>
            <input
              type="password"
              value={apiKey}
              onChange={(event) => changeApiKey(event.target.value)}
              autoComplete="new-password"
              disabled={busy || stale || (isLlm && clearKey)}
            />
            <small>仅在本轮请求中使用；保存成功后立即从组件状态清除。</small>
          </label>

          {isLlm ? (
            <>
              <label className={styles.check}>
                <input
                  type="checkbox"
                  checked={clearKey}
                  onChange={(event) => changeClearKey(event.target.checked)}
                  disabled={busy || stale}
                />
                <span>清除已存密钥（与填写新 key 互斥）</span>
              </label>
              <div className={styles.field}>
                <label htmlFor="provider-model-input">模型</label>
                <div className={styles.modelRow}>
                  <input
                    id="provider-model-input"
                    value={model}
                    onChange={(event) => setModel(event.target.value)}
                    autoComplete="off"
                    required
                    disabled={busy || stale}
                  />
                  <Button
                    type="button"
                    variant="secondary"
                    onClick={() => void fetchModels()}
                    disabled={busy || stale || modelsLoading}
                  >
                    {modelsLoading ? <Spinner label="正在获取模型" /> : null}
                    {modelsLoading ? "获取中…" : "获取模型ID"}
                  </Button>
                </div>
                <small>可手动填写，或从当前 Provider 获取模型列表后单选填入。</small>
              </div>
              {modelsError ? (
                <Alert tone="danger" title="获取模型 ID 失败">{modelsError}</Alert>
              ) : null}
              {modelsNotice ? <p className={styles.modelNotice} role="status">{modelsNotice}</p> : null}
              {modelOptions.length ? (
                <fieldset className={styles.modelPicker}>
                  <legend>获取到的模型 ID（单选）</legend>
                  <div className={styles.modelOptions}>
                    {modelOptions.map((option) => (
                      <label key={option} className={styles.modelOption}>
                        <input
                          type="radio"
                          name="provider-model-id"
                          value={option}
                          checked={model === option}
                          onChange={() => setModel(option)}
                          disabled={busy || stale}
                        />
                        <code>{option}</code>
                      </label>
                    ))}
                  </div>
                </fieldset>
              ) : null}
              <div className={styles.grid}>
                <label className={styles.field}>
                  <span>温度</span>
                  <input
                    type="number"
                    step="0.1"
                    min="0"
                    max="2"
                    value={temperature}
                    placeholder="继承默认"
                    onChange={(event) => setTemperature(event.target.value)}
                    disabled={busy || stale}
                  />
                  <small>留空表示继承全局默认。</small>
                </label>
                <label className={styles.field}>
                  <span>最大 token</span>
                  <input
                    type="number"
                    step="1"
                    min="1"
                    value={maxTokens}
                    placeholder="继承默认"
                    onChange={(event) => setMaxTokens(event.target.value)}
                    disabled={busy || stale}
                  />
                  <small>留空表示继承全局默认。</small>
                </label>
              </div>
            </>
          ) : null}
          <label className={styles.check}>
            <input type="checkbox" checked={enabled} onChange={(event) => setEnabled(event.target.checked)} disabled={busy || stale} />
            <span>启用此 Provider</span>
          </label>

          <div className={styles.actions}>
            <Button variant="ghost" onClick={requestClose} disabled={busy}>取消</Button>
            <Button type="submit" variant="primary" disabled={busy || stale || !dirty}>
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
        onCancel={() => { if (!busy) setDiscardOpen(false); }}
        onConfirm={() => { if (!busy) onClose(); }}
      />
    </>
  );
}
