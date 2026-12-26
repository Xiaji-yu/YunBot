import { useRef, useState } from "react";
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { ConfigLinks } from "../../components/ConfigLinks";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { PageHeader } from "../../components/PageHeader";
import { Spinner } from "../../components/Spinner";
import { EmptyPanel, ErrorPanel, LoadingPanel } from "../../components/StateViews";
import { useToast } from "../../components/Toast";
import { personaErrorMessage } from "./api";
import { PersonaEditor } from "./PersonaEditor";
import { usePersonaMutation, usePersonasQuery } from "./queries";
import type {
  PersonaConfirmation,
  PersonaGroupInput,
  PersonaListResponse,
  PersonaMutationInput,
  PersonaMutationResult,
  PersonaSaveInput,
  PersonaSummary,
} from "./types";
import styles from "./PersonaPage.module.css";

interface ActionMeta {
  kind: "save" | "delete" | "group";
  title: string;
  summary: string;
  confirmLabel: string;
  tone: "primary" | "danger";
  warning: string;
  success: string;
}

interface ConfirmationState {
  input: PersonaMutationInput;
  result: PersonaConfirmation;
  meta: ActionMeta;
}

function withConfirmation(input: PersonaMutationInput, result: PersonaConfirmation): PersonaMutationInput {
  const fields = {
    confirm_token: result.confirm_token,
    confirm_nonce: result.confirm_nonce,
  };
  if (input.kind === "save") return { kind: "save", payload: { ...input.payload, ...fields } };
  if (input.kind === "delete") return { kind: "delete", payload: { ...input.payload, ...fields } };
  return { kind: "group", payload: { ...input.payload, ...fields } };
}

const PREVIEW_LABELS: Record<string, string> = {
  name: "名字",
  description: "描述",
  default: "设为默认",
  body_len: "正文字数",
  overwrite: "覆盖同名文件",
  revision: "版本",
  group_id: "群号",
  persona: "人格",
  action: "操作",
};

function previewLabel(key: string): string {
  return PREVIEW_LABELS[key] ?? key;
}

function previewValue(key: string, value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (key === "overwrite") return value ? "是（先备份旧文件）" : "否";
  if (typeof value === "boolean") return value ? "是" : "否";
  if (Array.isArray(value)) return value.join(", ");
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function formatTime(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return "—";
  return new Date(value * 1000).toLocaleString();
}

function deleteBlockReason(persona: PersonaSummary, data: PersonaListResponse): string | null {
  if (persona.effective_default) {
    return "默认人格不能删除；请先设置其他有效默认人格。";
  }
  if (data.effective_default_known !== true) {
    return "当前 API 未提供 effective default，无法确认该人格是否可删除。";
  }
  if (persona.name === data.effective_default) {
    return "默认人格不能删除；请先设置其他有效默认人格。";
  }
  return null;
}

export function PersonaPage() {
  const personas = usePersonasQuery();
  const mutation = usePersonaMutation();
  const { toast } = useToast();
  const [editorName, setEditorName] = useState<string | null | undefined>(undefined);
  const [editorSession, setEditorSession] = useState(0);
  const [confirmation, setConfirmation] = useState<ConfirmationState | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const busyRef = useRef(false);
  const [groupId, setGroupId] = useState("");
  const [groupPersona, setGroupPersona] = useState("");

  function openEditor(name: string | null) {
    if (busy || busyRef.current) return;
    setError("");
    setEditorSession((current) => current + 1);
    setEditorName(name);
  }

  function finishResult(result: PersonaMutationResult, meta: ActionMeta) {
    if ("need_confirm" in result) return;
    toast(meta.success, "success");
    setConfirmation(null);
    if (meta.kind === "save") setEditorName(undefined);
    if (meta.kind === "group" && result.action === "save") setGroupId("");
  }

  async function runAction(input: PersonaMutationInput, meta: ActionMeta) {
    if (busy || busyRef.current) return;
    busyRef.current = true;
    setBusy(meta.kind);
    setError("");
    try {
      const result = await mutation.mutateAsync(input);
      if ("need_confirm" in result) {
        setConfirmation({ input, result, meta });
      } else {
        finishResult(result, meta);
      }
    } catch (cause) {
      const message = personaErrorMessage(cause);
      setError(message);
      toast(message, "error");
    } finally {
      busyRef.current = false;
      setBusy("");
    }
  }

  async function confirmAction() {
    if (!confirmation || busy || busyRef.current) return;
    busyRef.current = true;
    setBusy("confirm");
    setError("");
    try {
      const result = await mutation.mutateAsync(withConfirmation(confirmation.input, confirmation.result));
      if ("need_confirm" in result) {
        setConfirmation({ ...confirmation, result });
      } else {
        finishResult(result, confirmation.meta);
      }
    } catch (cause) {
      const message = personaErrorMessage(cause);
      setError(message);
      toast(message, "error");
      setConfirmation(null);
    } finally {
      busyRef.current = false;
      setBusy("");
    }
  }

  function savePersona(input: PersonaSaveInput) {
    void runAction({ kind: "save", payload: input }, {
      kind: "save",
      title: "确认保存人格",
      summary: `即将保存人格 ${input.name}。`,
      confirmLabel: "确认保存",
      tone: "primary",
      warning: "保存会写入审计；覆盖同名文件时会先备份，但没有 Web 恢复入口。设为默认可能改变未选择人格的用户的兜底。",
      success: `人格 ${input.name} 已保存。`,
    });
  }

  function deletePersona(persona: PersonaSummary) {
    if (!personas.data) return;
    const blocked = deleteBlockReason(persona, personas.data);
    if (blocked) {
      setError(blocked);
      return;
    }
    void runAction({ kind: "delete", payload: { name: persona.name } }, {
      kind: "delete",
      title: "删除人格",
      summary: `即将删除人格 ${persona.name}。`,
      confirmLabel: "确认删除",
      tone: "danger",
      warning: "文件将从人格目录移除，删除不可撤销；当前没有 Web 恢复入口。用户切换记录不会因此被清理。",
      success: `人格 ${persona.name} 已删除。`,
    });
  }

  function saveGroup() {
    const id = groupId.trim();
    const persona = groupPersona.trim();
    if (!/^[0-9]+$/.test(id)) {
      setError("群号必须是 ASCII 数字。");
      return;
    }
    if (!persona || !personas.data?.personas.some((item) => item.name === persona)) {
      setError("请选择当前存在的人格。");
      return;
    }
    setError("");
    const payload: PersonaGroupInput = { action: "save", group_id: id, persona };
    void runAction({ kind: "group", payload }, {
      kind: "group",
      title: "设置群人格",
      summary: `即将把群 ${id} 绑定到人格 ${persona}。`,
      confirmLabel: "确认绑定",
      tone: "primary",
      warning: "群内所有人会立即使用该人格，优先级最高；覆盖已有绑定立即生效，不需要重启。",
      success: `群 ${id} 已绑定人格 ${persona}。`,
    });
  }

  function clearGroup(id: string) {
    void runAction({ kind: "group", payload: { action: "delete", group_id: id } }, {
      kind: "group",
      title: "清除群人格",
      summary: `即将清除群 ${id} 的人格绑定。`,
      confirmLabel: "确认清除",
      tone: "danger",
      warning: "清除后本群会立即回落到用户选择或全局默认人格，不需要重启。",
      success: `群 ${id} 的人格绑定已清除。`,
    });
  }

  if (personas.isPending && !personas.data) return <LoadingPanel label="正在读取人格列表…" />;
  if (personas.isError && !personas.data) {
    return (
      <ErrorPanel
        title="人格列表读取失败"
        message={personaErrorMessage(personas.error)}
        onRetry={() => void personas.refetch()}
      />
    );
  }
  if (!personas.data) return null;

  const data = personas.data;
  const list = data.personas;
  const overwrite = confirmation?.result.preview.overwrite === true;
  const confirmWarning = overwrite
    ? "这会覆盖已有同名人格。后端会先备份旧文件并审计，但没有 Web 恢复入口；确认后不能在本页撤销。"
    : confirmation?.meta.warning;

  return (
    <div className={styles.page}>
      <PageHeader
        code="05"
        title="人格"
        description="维护机器人身份与行为设定；默认人格、群绑定与不可撤销风险都会明确标注。"
        actions={
          <Button
            type="button"
            variant="secondary"
            onClick={() => void personas.refetch()}
            disabled={personas.isFetching}
          >
            {personas.isFetching ? <Spinner label="正在刷新" /> : null}
            刷新人格列表
          </Button>
        }
      />

      <ConfigLinks links={[{ to: "/settings?cluster=persona", label: "人格成长配置" }]} />

      {!data.write_enabled ? (
        <Alert tone="warning" title="写面当前关闭">
          人格列表与群绑定可以查看，但新增、编辑、删除和绑定修改需要先启用 web 写面。
        </Alert>
      ) : null}
      {data.dir === null ? (
        <Alert tone="warning" title="人格目录不可用">
          人格管理器尚未初始化或目录不可用；当前空列表不代表已经删除任何人格。
        </Alert>
      ) : null}
      {personas.isError ? (
        <Alert tone="warning" title="自动刷新失败，当前显示上次成功读取的数据">
          {personaErrorMessage(personas.error)}
        </Alert>
      ) : null}
      {error ? <Alert tone="danger" title="操作未完成">{error}</Alert> : null}

      <section className={styles.section} aria-labelledby="persona-list-title">
        <div className={styles.sectionHeading}>
          <div>
            <span className="mono">PERSONA / LIBRARY</span>
            <h2 id="persona-list-title">人格列表</h2>
            <p>默认标记来自文件 frontmatter；只有后端明确返回 effective default 时才允许删除，否则保守禁用。</p>
          </div>
          <Button
            type="button"
            variant="primary"
            onClick={() => openEditor(null)}
            disabled={!data.write_enabled || Boolean(busy)}
          >
            新增人格
          </Button>
        </div>

        {list.length === 0 ? (
          data.dir === null ? (
            <EmptyPanel title="人格状态不可用" message="人格目录当前不可读；空列表不代表尚未配置或已删除。" />
          ) : (
            <EmptyPanel title="尚未配置人格" message="新增人格后，它才会出现在用户可切换列表中。" />
          )
        ) : (
          <div className={styles.personaList}>
            {list.map((persona) => {
              const blocked = deleteBlockReason(persona, data);
              const deleteHintId = `persona-delete-hint-${persona.name}`;
              return (
                <article key={persona.name} className={styles.personaCard} aria-labelledby={`persona-${persona.name}`}>
                  <div className={styles.personaMain}>
                    <div className={styles.personaTitle}>
                      {persona.default ? <span className={styles.defaultBadge}>默认</span> : null}
                      <h3 id={`persona-${persona.name}`}>{persona.name}</h3>
                    </div>
                    <p className={styles.description}>{persona.description || "暂无描述"}</p>
                    <small>更新于 {formatTime(persona.mtime)}</small>
                    {blocked ? <small id={deleteHintId} className={styles.deleteHint}>{blocked}</small> : null}
                  </div>
                  <div className={styles.actions}>
                    <Button
                      type="button"
                      variant="secondary"
                      aria-label={`编辑 ${persona.name}`}
                      onClick={() => openEditor(persona.name)}
                      disabled={!data.write_enabled || Boolean(busy)}
                    >
                      编辑
                    </Button>
                    <Button
                      type="button"
                      variant="danger"
                      aria-label={`删除 ${persona.name}`}
                      aria-describedby={blocked ? deleteHintId : undefined}
                      title={blocked ?? undefined}
                      onClick={() => deletePersona(persona)}
                      disabled={!data.write_enabled || Boolean(busy) || blocked !== null}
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

      <section className={styles.section} aria-labelledby="group-persona-title">
        <div className={styles.sectionHeading}>
          <div>
            <span className="mono">PERSONA / GROUP OVERRIDE</span>
            <h2 id="group-persona-title">群人格</h2>
            <p>群绑定优先级最高，保存或清除后立即生效；轮询只更新列表，不重建正在填写的表单。</p>
          </div>
        </div>
        <div className={styles.groupLayout}>
          <form
            className={styles.groupForm}
            onSubmit={(event) => { event.preventDefault(); saveGroup(); }}
          >
            <fieldset disabled={!data.write_enabled || Boolean(busy)}>
              <legend>设置群人格</legend>
              <label className={styles.field}>
                <span>群号（ASCII 数字）</span>
                <input
                  value={groupId}
                  onChange={(event) => { setGroupId(event.target.value); setError(""); }}
                  list="persona-known-groups"
                  inputMode="numeric"
                  autoComplete="off"
                  spellCheck={false}
                  placeholder="例如 123456789"
                />
              </label>
              <datalist id="persona-known-groups">
                {data.known_groups.map((id) => <option key={id} value={id} />)}
              </datalist>
              <label className={styles.field}>
                <span>人格</span>
                <select
                  value={groupPersona}
                  onChange={(event) => { setGroupPersona(event.target.value); setError(""); }}
                >
                  <option value="">选择人格</option>
                  {list.map((persona) => <option key={persona.name} value={persona.name}>{persona.name}</option>)}
                </select>
              </label>
              <Button type="submit" variant="primary" disabled={!data.write_enabled || Boolean(busy) || list.length === 0}>
                保存群绑定
              </Button>
            </fieldset>
          </form>

          <div className={styles.groupList}>
            {data.group_personas.length === 0 ? (
              <EmptyPanel title="尚未配置群人格" message="群聊当前使用用户选择或全局默认人格。" />
            ) : data.group_personas.map((binding) => (
              <article key={binding.group_id} className={styles.groupCard}>
                <div>
                  <strong>{binding.group_id}</strong>
                  <span> → {binding.persona}</span>
                </div>
                <Button
                  type="button"
                  variant="ghost"
                  aria-label={`清除群 ${binding.group_id} 的人格`}
                  onClick={() => clearGroup(binding.group_id)}
                  disabled={!data.write_enabled || Boolean(busy)}
                >
                  清除
                </Button>
              </article>
            ))}
          </div>
        </div>
      </section>

      <section className={styles.notes} aria-label="人格安全说明">
        <article>
          <span className="mono">DEFAULT</span>
          <h3>默认人格</h3>
          <p>默认人格不能删除。若环境变量指定了默认人格，文件上的 default 标记可能不同；当前 API 未返回 effective default 时，前端会禁用删除并说明原因。</p>
        </article>
        <article>
          <span className="mono">RECOVERY</span>
          <h3>备份与恢复</h3>
          <p>覆盖保存会生成滚动备份，删除不可撤销。备份文件不等于可一键恢复，当前 Web 没有恢复入口。</p>
        </article>
      </section>

      {editorName !== undefined ? (
        <PersonaEditor
          key={editorName ?? "new"}
          name={editorName}
          session={editorSession}
          busy={busy === "save" || busy === "confirm"}
          error={error}
          onClose={() => { if (busy !== "save" && busy !== "confirm") setEditorName(undefined); }}
          onSave={savePersona}
        />
      ) : null}

      <ConfirmDialog
        open={confirmation !== null}
        title={confirmation?.meta.title ?? "确认人格操作"}
        summary={confirmation?.meta.summary ?? ""}
        confirmLabel={confirmation?.meta.confirmLabel ?? "确认"}
        tone={confirmation?.meta.tone ?? "primary"}
        busy={busy === "confirm"}
        error=""
        warning={confirmWarning}
        onCancel={() => { if (busy !== "confirm") setConfirmation(null); }}
        onConfirm={() => void confirmAction()}
      >
        {confirmation ? (
          <>
            <dl className={styles.preview}>
              {Object.entries(confirmation.result.preview).map(([key, value]) => (
                <div key={key}><dt>{previewLabel(key)}</dt><dd>{previewValue(key, value)}</dd></div>
              ))}
            </dl>
            <p className={styles.expiry}>确认凭证 {confirmation.result.expires_in} 秒内有效；nonce 单次消费。</p>
          </>
        ) : null}
      </ConfirmDialog>
    </div>
  );
}
