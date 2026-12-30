import { useRef, useState } from "react";
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { ConfigLinks } from "../../components/ConfigLinks";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { Modal } from "../../components/Modal";
import { PageHeader } from "../../components/PageHeader";
import { Spinner } from "../../components/Spinner";
import { EmptyPanel, ErrorPanel, LoadingPanel } from "../../components/StateViews";
import { useToast } from "../../components/Toast";
import { apiErrorMessage } from "../../lib/api/settings";
import type {
  LlmProviderInput,
  SearchProviderInput,
} from "../../lib/api/providers";
import type {
  LlmProvider,
  LlmProviderMutationResult,
  ProviderConfirmation,
  ProviderModelsResult,
  SearchProvider,
  SearchProviderMutationResult,
} from "../../lib/api/types";
import { useSettingsQuery } from "../settings/queries";
import {
  useLlmProviderMutation,
  useSearchProviderMutation,
} from "./queries";
import { ProviderEditor, type ProviderEditorState } from "./ProviderEditor";
import styles from "./ModelsPage.module.css";

interface ConfirmationState {
  kind: "llm" | "search";
  input: LlmProviderInput | SearchProviderInput;
  result: ProviderConfirmation;
  title: string;
  summary: string;
  tone: "primary" | "danger";
}

interface ActionMeta {
  title: string;
  summary: string;
  tone?: "primary" | "danger";
}

const PREVIEW_LABELS: Record<string, string> = {
  id: "标识",
  name: "名称",
  protocol: "协议",
  format: "格式",
  model: "模型",
  endpoint: "端点",
  temperature: "温度",
  max_tokens: "最大 Token",
  enabled: "启用",
  key_set: "密钥状态",
  clear_key: "清除旧密钥",
  action: "操作",
  value: "值",
  description: "描述",
  default: "设为默认",
  group_id: "群号",
  persona: "人格",
  body_len: "正文字数",
  overwrite: "覆盖同名文件",
  revision: "版本",
};

function previewLabel(key: string): string {
  return PREVIEW_LABELS[key] ?? key;
}

function previewValue(key: string, value: unknown): string {
  if (value === null || value === undefined) {
    if (key === "temperature" || key === "max_tokens") return "继承默认";
    return "—";
  }
  if (key === "endpoint") return value === "" ? "使用格式默认端点" : String(value);
  if (key === "key_set") return value ? "已设置" : "未设置";
  if (key === "clear_key") return value ? "是（将清除旧密钥）" : "否";
  if (typeof value === "boolean") return value ? "是" : "否";
  if (Array.isArray(value)) return value.join(", ");
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function orderProvidersByActive(providers: LlmProvider[], activeId: string): LlmProvider[] {
  const active = providers.find((provider) => provider.id === activeId);
  if (!active || providers[0]?.id === activeId) return providers;
  return [active, ...providers.filter((provider) => provider.id !== activeId)];
}

export function ModelsPage() {
  const settings = useSettingsQuery(15_000);
  const llmMutation = useLlmProviderMutation();
  const searchMutation = useSearchProviderMutation();
  const { toast } = useToast();
  const [editor, setEditor] = useState<ProviderEditorState | null>(null);
  const [confirmation, setConfirmation] = useState<ConfirmationState | null>(null);
  const [confirmError, setConfirmError] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const busyRef = useRef(false);
  const [probe, setProbe] = useState<{ tone: "success" | "danger"; title: string; detail: string } | null>(null);
  const [modelsOpen, setModelsOpen] = useState(false);
  const [models, setModels] = useState<string[]>([]);

  const llm = settings.data?.llm ?? null;
  const modelConfig = settings.data?.model_config ?? null;

  function currentProvider(kind: "llm" | "search", id: string) {
    const providers = kind === "llm" ? llm?.providers : modelConfig?.search.providers;
    return providers?.find((provider) => provider.id === id) ?? null;
  }

  const editorProvider = editor?.provider ?? null;
  const editorStale = Boolean(
    editorProvider &&
      currentProvider(editor?.mode ?? "llm", editorProvider.id)?.revision !==
        editorProvider.revision,
  );
  const confirmationStale = (() => {
    if (!confirmation) return false;
    const expected = confirmation.input.expected_rev;
    if (!expected) return false;
    const id = confirmation.input.provider?.id ?? confirmation.input.id;
    if (!id) return false;
    return currentProvider(confirmation.kind, id)?.revision !== expected;
  })();

  function showResult(result: LlmProviderMutationResult | SearchProviderMutationResult, fallback: string) {
    if ("need_confirm" in result) return false;
    if ("action" in result) {
      toast(fallback, "success");
      return true;
    }
    if ("models" in result) {
      setModels(result.models);
      setModelsOpen(true);
      if (!result.ok) toast(result.detail || "模型列表读取失败", "error");
      return true;
    }
    if (result.ok) {
      setProbe({ tone: "success", title: "连接测试通过", detail: result.detail || "Provider 可访问。" });
      toast("连接测试通过", "success");
    } else {
      setProbe({ tone: "danger", title: "连接测试失败", detail: result.detail || "Provider 无法访问。" });
      toast(result.detail || "连接测试失败", "error");
    }
    return true;
  }

  async function runLlm(input: LlmProviderInput, meta: ActionMeta) {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(input.action);
    setError("");
    try {
      const result = await llmMutation.mutateAsync(input);
      if ("need_confirm" in result) {
        setConfirmation({ kind: "llm", input, result, ...meta, tone: meta.tone ?? "primary" });
        return;
      }
      showResult(result, meta.title);
      if ("action" in result) setEditor(null);
    } catch (cause) {
      const message = apiErrorMessage(cause);
      setError(message);
      toast(message, "error");
    } finally {
      busyRef.current = false;
      setBusy("");
    }
  }

  async function fetchEditorModels(
    provider: Partial<LlmProvider> & { api_key?: string },
  ): Promise<ProviderModelsResult> {
    const input: LlmProviderInput = { action: "models", provider };
    if (provider.id) input.id = provider.id;
    const result = await llmMutation.mutateAsync(input);
    if (!("models" in result)) {
      throw new Error("模型列表结果异常，请稍后重试。");
    }
    return result;
  }

  async function runSearch(input: SearchProviderInput, meta: ActionMeta) {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(input.action);
    setError("");
    try {
      const result = await searchMutation.mutateAsync(input);
      if ("need_confirm" in result) {
        setConfirmation({ kind: "search", input, result, ...meta, tone: meta.tone ?? "primary" });
        return;
      }
      showResult(result, meta.title);
      if ("action" in result) setEditor(null);
    } catch (cause) {
      const message = apiErrorMessage(cause);
      setError(message);
      toast(message, "error");
    } finally {
      busyRef.current = false;
      setBusy("");
    }
  }

  async function confirmAction() {
    if (!confirmation || confirmationStale || busyRef.current) return;
    busyRef.current = true;
    setBusy("confirm");
    setConfirmError("");
    try {
      const payload = {
        ...confirmation.input,
        confirm_token: confirmation.result.confirm_token,
        confirm_nonce: confirmation.result.confirm_nonce,
      };
      const result = confirmation.kind === "llm"
        ? await llmMutation.mutateAsync(payload as LlmProviderInput)
        : await searchMutation.mutateAsync(payload as SearchProviderInput);
      if (!("action" in result)) throw new Error("确认结果异常，请刷新后重试。");
      toast(confirmation.title, "success");
      setConfirmation(null);
      setEditor(null);
    } catch (cause) {
      setConfirmError(apiErrorMessage(cause));
    } finally {
      busyRef.current = false;
      setBusy("");
    }
  }

  function saveEditor(input: LlmProviderInput | SearchProviderInput) {
    if (!editor) return;
    if (editorStale) {
      setError("配置已在其他会话更新，请关闭并重新打开最新配置后再保存。");
      return;
    }
    if (editor.mode === "llm") {
      void runLlm(input as LlmProviderInput, {
        title: editor.provider ? "LLM Provider 已保存" : "LLM Provider 已添加",
        summary: editor.provider ? "保存后将更新这条模型线路。" : "保存后将新增一条模型线路。",
      });
    } else {
      void runSearch(input as SearchProviderInput, {
        title: editor.provider ? "搜索源已保存" : "搜索源已添加",
        summary: editor.provider ? "保存后将更新这条搜索线路。" : "保存后将新增一条搜索线路。",
      });
    }
  }

  function moveProvider(kind: "llm" | "search", id: string, direction: -1 | 1) {
    const activeId = llm?.active_id ?? "";
    const providers = kind === "llm"
      ? orderProvidersByActive(llm?.providers ?? [], activeId)
      : modelConfig?.search.providers ?? [];
    const index = providers.findIndex((provider) => provider.id === id);
    const target = index + direction;
    if (index < 0 || target < 0 || target >= providers.length) return;
    if (kind === "llm" && activeId && (providers[index].id === activeId || providers[target].id === activeId)) return;
    const ids = providers.map((provider) => provider.id);
    [ids[index], ids[target]] = [ids[target], ids[index]];
    const meta = { title: "线路顺序已更新", summary: "故障转移将按新顺序执行。", tone: "primary" as const };
    if (kind === "llm") void runLlm({ action: "reorder", ids }, meta);
    else void runSearch({ action: "reorder", ids }, meta);
  }

  if (settings.isPending && !settings.data) return <LoadingPanel label="正在读取模型与检索配置…" />;
  if (settings.isError && !settings.data) {
    return <ErrorPanel title="模型配置读取失败" message={apiErrorMessage(settings.error)} onRetry={() => void settings.refetch()} />;
  }
  if (!settings.data || (!llm && !modelConfig)) {
    return <EmptyPanel title="暂无模型配置" description="模型与检索配置尚未加载，请稍后刷新。" />;
  }

  const data = settings.data;
  const activeId = llm?.active_id ?? "";
  const providers = orderProvidersByActive(llm?.providers ?? [], activeId);
  const firstMovableIndex = providers.some((provider) => provider.id === activeId) ? 1 : 0;
  const searchProviders = modelConfig?.search.providers ?? [];

  return (
    <div className={styles.page}>
      <PageHeader
        code="02"
        title="模型与检索"
        description="管理 LLM 线路、Embedding 与搜索源；密钥只写不回显。"
        actions={
          <Button variant="secondary" onClick={() => void settings.refetch()} disabled={settings.isFetching}>
            {settings.isFetching ? <Spinner label="正在刷新" /> : null}
            刷新配置
          </Button>
        }
      />

      <ConfigLinks
        links={[
          { to: "/settings?cluster=llm", label: "模型与 LLM" },
          { to: "/settings?cluster=embedding", label: "Embedding 与向量" },
          { to: "/settings?cluster=search", label: "搜索" },
        ]}
      />

      {settings.isError ? (
        <Alert tone="warning" title="自动刷新失败，当前显示上次成功读取的数据">
          {apiErrorMessage(settings.error)}
        </Alert>
      ) : null}
      {data.errors.length ? (
        <Alert tone="warning" title="部分配置读取不完整">
          {data.errors.join("；")}
        </Alert>
      ) : null}
      {!data.write_enabled ? (
        <Alert tone="warning" title="写面当前关闭">配置可以查看，但保存、测试与删除操作需要先启用 web 写面。</Alert>
      ) : null}
      {error ? <Alert tone="danger" title="操作未完成">{error}</Alert> : null}
      {probe ? (
        <Alert tone={probe.tone === "success" ? "success" : "danger"} title={probe.title}>
          {probe.detail}
        </Alert>
      ) : null}

      <section className={styles.statusGrid} aria-label="当前模型状态">
        <article className={styles.statusCard}>
          <span className="mono">LLM / LIVE</span>
          <strong>{llm?.active || "未配置"}</strong>
          <p>{llm ? `${llm.line === "fallback" ? "备用线路" : "主线路"} · ${llm.source}` : "LLM 状态不可用"}</p>
          <small>主模型：{llm?.primary || "—"}</small>
        </article>
        <article className={styles.statusCard}>
          <span className="mono">EMBEDDING / BOOT</span>
          <strong>{modelConfig?.embedding.model || "未配置"}</strong>
          <p>向量维度 {modelConfig?.embedding.dim ?? "—"}</p>
          <small>端点：{modelConfig?.embedding.endpoint_set ? "已设置" : "未设置"} · 密钥：{modelConfig?.embedding.key_set ? "已设置" : "未设置"}</small>
        </article>
        <article className={styles.statusCard}>
          <span className="mono">SEARCH / LIVE</span>
          <strong>{modelConfig?.search.degraded ? "降级运行" : `${searchProviders.length} 个搜索源`}</strong>
          <p>{modelConfig?.search.lang || "—"} · 最多 {modelConfig?.search.max_results ?? "—"} 条</p>
          <small>{modelConfig?.search.degraded ? "搜索配置损坏，当前使用环境变量回落源。" : "按顺序探测，失败自动切换。"}</small>
        </article>
      </section>

      {llm ? (
        <section className={styles.section} aria-labelledby="llm-providers">
          <div className={styles.sectionHeading}>
            <div>
              <span className="mono">MODEL ROUTING</span>
              <h2 id="llm-providers">LLM Providers</h2>
              <p>活跃 Provider 接收请求，后续线路作为故障转移。</p>
            </div>
            <Button variant="primary" onClick={() => { setError(""); setEditor({ mode: "llm", provider: null }); }} disabled={!data.write_enabled}>
              新增 Provider
            </Button>
          </div>
          <div className={styles.providerList}>
            {providers.map((provider, index) => (
              <ProviderCard
                key={provider.id}
                provider={provider}
                active={provider.id === activeId}
                total={providers.length}
                canMoveUp={provider.id !== activeId && index > firstMovableIndex}
                canMoveDown={provider.id !== activeId && index < providers.length - 1}
                busy={busy}
                writeEnabled={data.write_enabled}
                onEdit={() => { setError(""); setEditor({ mode: "llm", provider }); }}
                onSetActive={() => void runLlm({ action: "set_active", id: provider.id }, { title: "活跃 Provider 已切换", summary: `后续新请求将使用 ${provider.name}。` })}
                onMove={(direction) => moveProvider("llm", provider.id, direction)}
                onTest={() => void runLlm({ action: "test", id: provider.id }, { title: "连接测试完成", summary: "" })}
                onModels={() => void runLlm({ action: "models", id: provider.id }, { title: "模型列表已读取", summary: "" })}
                onDelete={() => void runLlm({ action: "delete", id: provider.id, expected_rev: provider.revision }, { title: "LLM Provider 已删除", summary: `删除 ${provider.name} 后，后续请求将使用其他线路。`, tone: "danger" })}
              />
            ))}
            {providers.length === 0 ? <EmptyPanel title="尚未配置 LLM Provider" description="新增一条线路后才能开始处理模型请求。" /> : null}
          </div>
        </section>
      ) : (
        <Alert tone="warning" title="LLM 状态不可用">总览与设置中的 LLM 状态暂时无法读取，请查看后端错误或稍后刷新。</Alert>
      )}

      {modelConfig ? (
        <section className={styles.section} aria-labelledby="search-providers">
          <div className={styles.sectionHeading}>
            <div>
              <span className="mono">RETRIEVAL</span>
              <h2 id="search-providers">搜索源</h2>
              <p>搜索按列表顺序降级，Endpoint 与密钥仅用于服务端探测。</p>
            </div>
            <Button variant="primary" onClick={() => { setError(""); setEditor({ mode: "search", provider: null }); }} disabled={!data.write_enabled}>
              新增搜索源
            </Button>
          </div>
          <div className={styles.providerList}>
            {searchProviders.map((provider, index) => (
              <SearchCard
                key={provider.id}
                provider={provider}
                index={index}
                total={searchProviders.length}
                busy={busy}
                writeEnabled={data.write_enabled}
                onEdit={() => { setError(""); setEditor({ mode: "search", provider }); }}
                onMove={(direction) => moveProvider("search", provider.id, direction)}
                onTest={() => void runSearch({ action: "test", id: provider.id }, { title: "连接测试完成", summary: "" })}
                onDelete={() => void runSearch({ action: "delete", id: provider.id, expected_rev: provider.revision }, { title: "搜索源已删除", summary: `删除 ${provider.name} 后，检索将使用剩余线路。`, tone: "danger" })}
              />
            ))}
            {searchProviders.length === 0 ? <EmptyPanel title="尚未配置搜索源" description="新增搜索源后，知识库检索才能使用外部搜索。" /> : null}
          </div>
        </section>
      ) : null}

      {editor ? (
        <ProviderEditor
          state={editor}
          protocols={llm?.protocols ?? []}
          formats={modelConfig?.search.formats ?? []}
          busy={busy === "save" || busy === "confirm"}
          stale={editorStale}
          error={error}
          onClose={() => { if (!busyRef.current) setEditor(null); }}
          onSave={saveEditor}
          onFetchModels={fetchEditorModels}
        />
      ) : null}

      <ConfirmDialog
        open={confirmation !== null}
        title={confirmation?.title ?? "确认操作"}
        summary={confirmation?.summary ?? ""}
        confirmLabel="确认执行"
        tone={confirmation?.tone ?? "primary"}
        busy={busy === "confirm"}
        confirmDisabled={confirmationStale}
        error={
          confirmationStale
            ? "配置已在其他会话更新，此确认已失效。请关闭后刷新并基于最新配置重新发起。"
            : confirmError
        }
        onCancel={() => { if (busy !== "confirm") { setConfirmation(null); setConfirmError(""); } }}
        onConfirm={() => void confirmAction()}
      >
        {confirmation ? (
          <>
            <dl className={styles.preview}>
              {Object.entries(confirmation.result.preview).map(([key, value]) => (
                <div key={key}><dt>{previewLabel(key)}</dt><dd>{previewValue(key, value)}</dd></div>
              ))}
            </dl>
            <p className={styles.expiry}>确认凭证 {confirmation.result.expires_in} 秒内有效；过期后需要重新发起。</p>
          </>
        ) : null}
      </ConfirmDialog>

      <Modal open={modelsOpen} title="可用模型" eyebrow="MODEL CATALOG" onClose={() => setModelsOpen(false)}>
        {models.length ? (
          <ul className={styles.modelList}>
            {models.map((model) => <li key={model}><code>{model}</code></li>)}
          </ul>
        ) : (
          <EmptyPanel title="没有返回可用模型" description="Provider 可能未实现模型列表接口，或当前密钥没有读取权限。" />
        )}
      </Modal>
    </div>
  );
}

function ProviderCard({
  provider,
  active,
  total,
  canMoveUp,
  canMoveDown,
  busy,
  writeEnabled,
  onEdit,
  onSetActive,
  onMove,
  onTest,
  onModels,
  onDelete,
}: {
  provider: LlmProvider;
  active: boolean;
  total: number;
  canMoveUp: boolean;
  canMoveDown: boolean;
  busy: string;
  writeEnabled: boolean;
  onEdit: () => void;
  onSetActive: () => void;
  onMove: (direction: -1 | 1) => void;
  onTest: () => void;
  onModels: () => void;
  onDelete: () => void;
}) {
  return (
    <article className={`${styles.providerCard} ${active ? styles.activeCard : ""}`}>
      <div className={styles.providerMain}>
        <div className={styles.providerTitle}>
          <span className={`${styles.stateBadge} ${active ? styles.stateActive : ""}`}>{active ? "ACTIVE" : "STANDBY"}</span>
          <h3>{provider.name}</h3>
          <code>{provider.id}</code>
        </div>
        <p className={styles.endpoint}>{provider.endpoint || "未设置端点"}</p>
        <dl className={styles.providerFacts}>
          <div><dt>协议</dt><dd>{provider.protocol}</dd></div>
          <div><dt>模型</dt><dd>{provider.model || "—"}</dd></div>
          <div><dt>温度</dt><dd>{provider.temperature ?? "默认"}</dd></div>
          <div><dt>最大 Token</dt><dd>{provider.max_tokens ?? "默认"}</dd></div>
          <div><dt>密钥</dt><dd>{provider.key_set ? "已设置" : "未设置"}</dd></div>
          <div><dt>状态</dt><dd>{provider.enabled ? "启用" : "停用"}</dd></div>
        </dl>
      </div>
      <div className={styles.providerActions}>
        <Button variant="secondary" onClick={onEdit} disabled={!writeEnabled || Boolean(busy)}>编辑</Button>
        <Button variant="ghost" onClick={onSetActive} disabled={!writeEnabled || active || !provider.enabled || Boolean(busy)}>设为活跃</Button>
        <Button variant="ghost" onClick={onTest} disabled={!writeEnabled || Boolean(busy)}>{busy === "test" ? <Spinner label="正在测试" /> : null}测试</Button>
        <Button variant="ghost" onClick={onModels} disabled={!writeEnabled || Boolean(busy)}>模型列表</Button>
        <Button variant="ghost" onClick={() => onMove(-1)} disabled={!writeEnabled || !canMoveUp || Boolean(busy)} aria-label={`上移 ${provider.name}`}>↑</Button>
        <Button variant="ghost" onClick={() => onMove(1)} disabled={!writeEnabled || !canMoveDown || Boolean(busy)} aria-label={`下移 ${provider.name}`}>↓</Button>
        <Button variant="danger" onClick={onDelete} disabled={!writeEnabled || total <= 1 || Boolean(busy)}>删除</Button>
      </div>
    </article>
  );
}

function SearchCard({
  provider,
  index,
  total,
  busy,
  writeEnabled,
  onEdit,
  onMove,
  onTest,
  onDelete,
}: {
  provider: SearchProvider;
  index: number;
  total: number;
  busy: string;
  writeEnabled: boolean;
  onEdit: () => void;
  onMove: (direction: -1 | 1) => void;
  onTest: () => void;
  onDelete: () => void;
}) {
  return (
    <article className={styles.providerCard}>
      <div className={styles.providerMain}>
        <div className={styles.providerTitle}>
          <span className={styles.stateBadge}>{String(index + 1).padStart(2, "0")}</span>
          <h3>{provider.name}</h3>
          <code>{provider.id}</code>
        </div>
        <p className={styles.endpoint}>{provider.endpoint || "未设置端点"}</p>
        <dl className={styles.providerFacts}>
          <div><dt>格式</dt><dd>{provider.format}</dd></div>
          <div><dt>密钥</dt><dd>{provider.key_set ? "已设置" : "未设置"}</dd></div>
          <div><dt>状态</dt><dd>{provider.enabled ? "启用" : "停用"}</dd></div>
        </dl>
      </div>
      <div className={styles.providerActions}>
        <Button variant="secondary" onClick={onEdit} disabled={!writeEnabled || Boolean(busy)}>编辑</Button>
        <Button variant="ghost" onClick={onTest} disabled={!writeEnabled || Boolean(busy)}>{busy === "test" ? <Spinner label="正在测试" /> : null}测试</Button>
        <Button variant="ghost" onClick={() => onMove(-1)} disabled={!writeEnabled || index === 0 || Boolean(busy)} aria-label={`上移 ${provider.name}`}>↑</Button>
        <Button variant="ghost" onClick={() => onMove(1)} disabled={!writeEnabled || index === total - 1 || Boolean(busy)} aria-label={`下移 ${provider.name}`}>↓</Button>
        <Button variant="danger" onClick={onDelete} disabled={!writeEnabled || total <= 1 || Boolean(busy)}>删除</Button>
      </div>
    </article>
  );
}
