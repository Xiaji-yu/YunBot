import { useId, useState, type ChangeEvent, type FormEvent } from "react";
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { Drawer } from "../../components/Drawer";
import { EmptyPanel, ErrorPanel, LoadingPanel } from "../../components/StateViews";
import { personaErrorMessage } from "./api";
import { PersonaImportError, readPersonaFile } from "./frontmatter";
import { usePersonaDetailQuery } from "./queries";
import { useUnsavedChangesGuard } from "../../lib/navigationGuard";
import type { PersonaDetail, PersonaSaveInput } from "./types";
import styles from "./PersonaEditor.module.css";

interface Draft {
  name: string;
  description: string;
  body: string;
  default: boolean;
}

const EMPTY_DRAFT: Draft = { name: "", description: "", body: "", default: false };

function charCount(value: string): number {
  return Array.from(value).length;
}

function toDraft(detail: PersonaDetail | null): Draft {
  return detail
    ? {
        name: detail.name,
        description: detail.description,
        body: detail.body,
        default: detail.default,
      }
    : { ...EMPTY_DRAFT };
}

export function PersonaEditor({
  name,
  session,
  busy,
  error,
  onClose,
  onSave,
}: {
  name: string | null;
  session: number;
  busy: boolean;
  error: string;
  onClose: () => void;
  onSave: (input: PersonaSaveInput) => void;
}) {
  const detail = usePersonaDetailQuery(name, session);
  const close = () => { if (!busy) onClose(); };

  if (name && (detail.isPending || detail.isFetching)) {
    return (
      <Drawer open size="wide" eyebrow="PERSONA / EDIT" title="读取人格中" closeLabel="关闭人格编辑器" busy={busy} onClose={close}>
        <LoadingPanel label="正在读取人格正文…" />
      </Drawer>
    );
  }
  if (name && detail.isError && !detail.data) {
    return (
      <Drawer open size="wide" eyebrow="PERSONA / EDIT" title="人格读取失败" closeLabel="关闭人格编辑器" busy={busy} onClose={close}>
        <ErrorPanel
          title="无法读取人格正文"
          message={personaErrorMessage(detail.error)}
          onRetry={() => void detail.refetch()}
        />
      </Drawer>
    );
  }
  if (name && !detail.data) {
    return (
      <Drawer open size="wide" eyebrow="PERSONA / EDIT" title="人格不可用" closeLabel="关闭人格编辑器" busy={busy} onClose={close}>
        <EmptyPanel title="人格详情不可用" message="读取失败或详情缺失；请刷新列表后重新选择。" />
      </Drawer>
    );
  }

  return (
    <PersonaEditorForm
      key={name ?? "new"}
      name={name}
      initial={name ? detail.data ?? null : null}
      busy={busy}
      error={error}
      refreshWarning={name && detail.isError ? personaErrorMessage(detail.error) : ""}
      onClose={onClose}
      onSave={onSave}
    />
  );
}

function PersonaEditorForm({
  name,
  initial,
  busy,
  error,
  refreshWarning,
  onClose,
  onSave,
}: {
  name: string | null;
  initial: PersonaDetail | null;
  busy: boolean;
  error: string;
  refreshWarning: string;
  onClose: () => void;
  onSave: (input: PersonaSaveInput) => void;
}) {
  const [baseline] = useState(() => toDraft(initial));
  const [draft, setDraft] = useState(() => toDraft(initial));
  const [validation, setValidation] = useState("");
  const [importError, setImportError] = useState("");
  const [importing, setImporting] = useState(false);
  const [discardOpen, setDiscardOpen] = useState(false);
  const titleId = useId();
  const dirty = JSON.stringify(draft) !== JSON.stringify(baseline);

  useUnsavedChangesGuard(dirty);

  function update<K extends keyof Draft>(key: K, value: Draft[K]) {
    setDraft((current) => ({ ...current, [key]: value }));
    setValidation("");
    setImportError("");
  }

  async function handleImportFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    setValidation("");
    setImportError("");
    setImporting(true);
    try {
      const imported = await readPersonaFile(file);
      setDraft((current) => ({
        name: name !== null ? current.name : imported.name,
        description: imported.description,
        body: imported.body,
        default: imported.default,
      }));
    } catch (cause) {
      const message =
        cause instanceof PersonaImportError
          ? cause.message
          : "导入人格文件失败，请检查文件内容与编码。";
      setImportError(message);
    } finally {
      setImporting(false);
    }
  }

  function requestClose() {
    if (busy) return;
    if (dirty) setDiscardOpen(true);
    else onClose();
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || importing) return;
    setValidation("");
    setImportError("");
    const personaName = draft.name.trim();
    const description = draft.description.trim();
    if (!/^[A-Za-z0-9_-]+$/.test(personaName)) {
      setValidation("名字只能使用字母、数字、_ 和 -。");
      return;
    }
    if (charCount(description) > 500) {
      setValidation("描述不能超过 500 字。");
      return;
    }
    if (charCount(draft.body) > 20_000) {
      setValidation("正文不能超过 20000 字。");
      return;
    }
    onSave({
      name: personaName,
      description,
      body: draft.body,
      default: draft.default,
    });
  }

  const message = importError || validation || error;
  const descriptionLength = charCount(draft.description);
  const bodyLength = charCount(draft.body);

  return (
    <>
      <Drawer
        open
        size="wide"
        eyebrow="PERSONA / EDITOR"
        title={name ? `编辑人格 · ${name}` : "新增人格"}
        closeLabel="关闭人格编辑器"
        busy={busy}
        onClose={requestClose}
      >
        <form className={styles.form} onSubmit={submit} aria-labelledby={titleId}>
          <h3 id={titleId} className={styles.visuallyHidden}>{name ? `编辑人格 ${name}` : "新增人格"}</h3>
          <div className={styles.notice}>
            <strong>{name ? "同名保存会覆盖旧文件" : "新人格将写入人格目录"}</strong>
            <p>覆盖或删除前后端会先生成 0600 备份并写入审计，但没有 Web 恢复入口。正文只用于当前编辑与确认，不进入日志或浏览器存储。</p>
          </div>
          {refreshWarning ? (
            <Alert tone="warning" title="自动刷新失败，当前显示上次成功读取的数据">
              {refreshWarning}
            </Alert>
          ) : null}
          {message ? <Alert tone="danger" title="无法保存">{message}</Alert> : null}

          <fieldset className={styles.fieldset} disabled={busy || importing}>
            <legend>人格内容</legend>
            <div className={styles.field}>
              <label htmlFor={`${titleId}-import`}>从旧版 .md 文件导入</label>
              <input
                id={`${titleId}-import`}
                type="file"
                accept=".md,.markdown,.txt,text/markdown,text/plain"
                onChange={(event) => void handleImportFile(event)}
                disabled={busy || importing}
              />
              <small>解析 frontmatter 预填名字/描述/正文/默认标记；最终仍通过两段确认保存。</small>
            </div>
            <label className={styles.field}>
              <span>名字</span>
              <input
                value={draft.name}
                onChange={(event) => update("name", event.target.value)}
                readOnly={name !== null}
                autoComplete="off"
                spellCheck={false}
                required
              />
              <small>字母、数字、_ 和 -；编辑时不可改名。</small>
            </label>
            <label className={styles.field}>
              <span>描述（{descriptionLength}/500）</span>
              <input
                value={draft.description}
                onChange={(event) => update("description", event.target.value)}
                autoComplete="off"
              />
            </label>
            <label className={styles.field}>
              <span>正文（{bodyLength}/20000）</span>
              <textarea
                value={draft.body}
                onChange={(event) => update("body", event.target.value)}
                rows={14}
                spellCheck={false}
              />
            </label>
            <label className={styles.check}>
              <input
                type="checkbox"
                checked={draft.default}
                onChange={(event) => update("default", event.target.checked)}
              />
              <span>设为默认人格</span>
            </label>
            <p className={styles.hint}>多个 default 时按名称排序取第一个；环境变量指定的默认人格以后端判定为准。</p>
          </fieldset>

          <div className={styles.actions}>
            <Button type="button" variant="ghost" onClick={requestClose} disabled={busy || importing}>取消</Button>
            <Button type="submit" variant="primary" disabled={busy || importing || !dirty}>
              {busy ? "正在保存…" : importing ? "正在读取文件…" : "检查并保存"}
            </Button>
          </div>
        </form>
      </Drawer>
      <ConfirmDialog
        open={discardOpen}
        title="放弃未保存修改？"
        summary="人格表单仍有未保存内容，关闭后不会写入服务端。"
        confirmLabel="放弃修改"
        tone="danger"
        onCancel={() => { if (!busy) setDiscardOpen(false); }}
        onConfirm={() => { if (!busy) onClose(); }}
      >
        <p className={styles.confirmText}>关闭后需要重新打开并填写；正文不会保留在浏览器存储中。</p>
      </ConfirmDialog>
    </>
  );
}
