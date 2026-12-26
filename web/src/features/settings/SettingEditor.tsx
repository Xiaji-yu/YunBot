import { useId, useMemo, useRef, useState } from "react";
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { Drawer } from "../../components/Drawer";
import { Spinner } from "../../components/Spinner";
import { useToast } from "../../components/Toast";
import { apiErrorMessage } from "../../lib/api/settings";
import { useUnsavedChangesGuard } from "../../lib/navigationGuard";
import type {
  SettingConfirmation,
  SettingItem,
  SettingKind,
  SettingPreview,
  SettingValue,
  SettingWriteResult,
} from "../../lib/api/types";
import { normalizeBool } from "./boolean";
import { usePreviewSetting, useWriteSetting, type SettingWriteInput } from "./queries";
import styles from "./SettingEditor.module.css";

function valueText(value: SettingValue | undefined, kind?: SettingKind): string {
  if (value === null || value === undefined || value === "") return "未设置";
  if (kind === "bool") {
    const parsed = normalizeBool(value);
    if (parsed !== null) return parsed ? "开启" : "关闭";
  }
  if (Array.isArray(value)) return value.length ? value.join(", ") : "未设置";
  if (typeof value === "boolean") return value ? "开启" : "关闭";
  return String(value);
}

function initialValue(item: SettingItem): string {
  if (item.secret) return "";
  if (item.kind === "bool") {
    const parsed = normalizeBool(item.value ?? item.default);
    return parsed === null ? "" : parsed ? "true" : "false";
  }
  const value = item.value ?? item.default;
  if (value === null || value === undefined) return "";
  if (Array.isArray(value)) return value.join(",");
  if (typeof value === "boolean") return value ? "true" : "false";
  return String(value);
}

function freezeItem(item: SettingItem): SettingItem {
  return {
    ...item,
    default: Array.isArray(item.default) ? [...item.default] : item.default,
    value: Array.isArray(item.value) ? [...item.value] : item.value,
    options: [...item.options],
  };
}

function SecretValue({
  value,
  secret,
  isSet,
  clear,
}: {
  value?: SettingValue;
  secret: boolean;
  isSet?: boolean;
  clear?: boolean;
}) {
  if (secret) {
    if (clear) return <span>将清除（恢复未设置）</span>;
    if (typeof value === "boolean") {
      return <span>{value ? "已设置（值不回显）" : "未设置"}</span>;
    }
    if (typeof isSet === "boolean") {
      return <span>{isSet ? "已设置（值不回显）" : "未设置"}</span>;
    }
    return (
      <span>
        {value === null || value === undefined || value === ""
          ? "未设置"
          : "已设置（值不回显）"}
      </span>
    );
  }
  return <span>{valueText(value)}</span>;
}

export function SettingEditor({
  item: currentItem,
  writeEnabled = true,
  lockedReason,
  onClose,
  onSaved,
}: {
  item: SettingItem;
  writeEnabled?: boolean;
  lockedReason?: string;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { toast } = useToast();
  const previewMutation = usePreviewSetting();
  const writeMutation = useWriteSetting();
  const [item] = useState(() => freezeItem(currentItem));
  const [draft, setDraft] = useState(() => initialValue(item));
  const [clear, setClear] = useState(false);
  const [showSecret, setShowSecret] = useState(false);
  const [preview, setPreview] = useState<SettingPreview | null>(null);
  const [confirmation, setConfirmation] = useState<SettingConfirmation | null>(null);
  const [pendingWrite, setPendingWrite] = useState<SettingWriteInput | null>(null);
  const [discardOpen, setDiscardOpen] = useState(false);
  const [error, setError] = useState("");
  const [confirmError, setConfirmError] = useState("");
  const [previewing, setPreviewing] = useState(false);
  const [saving, setSaving] = useState(false);
  const previewInFlight = useRef(false);
  const saveInFlight = useRef(false);
  const previewSeq = useRef(0);
  const listId = useId();
  const initial = useMemo(() => initialValue(item), [item]);
  const dataChanged = currentItem.key !== item.key
    || currentItem.rev !== item.rev
    || currentItem.writable !== item.writable;
  const canEdit = writeEnabled
    && item.writable
    && currentItem.writable
    && !dataChanged
    && !lockedReason;
  const dirty = clear || (item.secret ? draft !== "" : draft !== initial);
  const writeBusy = writeMutation.isPending || saving;
  const previewPending = previewMutation.isPending || previewing;
  const busy = writeBusy || previewPending;
  const confirmationBlock = dataChanged
    ? "配置数据已变化，请取消并刷新后重新编辑。当前确认已停用。"
    : !writeEnabled
      ? "配置写面已关闭，当前确认已停用。请取消并刷新后重新编辑。"
      : lockedReason
        ? lockedReason
        : !item.writable || !currentItem.writable
          ? "配置写入能力已变化，当前确认已停用。请取消并刷新后重新编辑。"
          : "";

  useUnsavedChangesGuard(dirty);

  function requestClose() {
    if (busy) return;
    if (dirty) setDiscardOpen(true);
    else onClose();
  }

  function changeDraft(value: string) {
    previewSeq.current += 1;
    setDraft(value);
    setClear(false);
    setPreview(null);
    setError("");
  }

  function toggleClear(checked: boolean) {
    previewSeq.current += 1;
    setClear(checked);
    setPreview(null);
    setError("");
  }

  async function onPreview() {
    if (
      !canSave()
      || previewPending
      || writeBusy
      || previewInFlight.current
      || confirmation !== null
    ) return;
    previewInFlight.current = true;
    setPreviewing(true);
    const seq = ++previewSeq.current;
    setError("");
    setPreview(null);
    try {
      const result = await previewMutation.mutateAsync({
        key: item.key,
        value: clear ? "" : draft,
        clear,
      });
      if (seq === previewSeq.current) setPreview(result);
    } catch (cause) {
      if (seq === previewSeq.current) setError(apiErrorMessage(cause));
    } finally {
      previewInFlight.current = false;
      setPreviewing(false);
    }
  }

  function canSave() {
    return canEdit
      && dirty
      && !writeBusy
      && !previewPending
      && !previewInFlight.current
      && !saveInFlight.current
      && confirmation === null
      && (!item.secret || clear || draft !== "");
  }

  function finish(result: SettingWriteResult) {
    toast(
      result.effective === "boot"
        ? `${item.label} 已保存，重启后生效。`
        : `${item.label} 已保存并生效。`,
      "success",
    );
    onSaved();
  }

  async function onSave() {
    if (
      !canSave()
      || writeBusy
      || previewPending
      || saveInFlight.current
      || confirmation !== null
    ) return;
    saveInFlight.current = true;
    setSaving(true);
    setError("");
    const input: SettingWriteInput = {
      key: item.key,
      value: clear ? "" : draft,
      clear,
      base_rev: item.rev,
    };
    setPendingWrite(input);
    try {
      const result = await writeMutation.mutateAsync(input);
      if ("need_confirm" in result) {
        setConfirmError("");
        setConfirmation(result);
      } else {
        setPendingWrite(null);
        finish(result);
      }
    } catch (cause) {
      setPendingWrite(null);
      setError(apiErrorMessage(cause));
    } finally {
      saveInFlight.current = false;
      setSaving(false);
    }
  }

  function cancelConfirmation() {
    if (writeBusy) return;
    setConfirmation(null);
    setPendingWrite(null);
    setConfirmError("");
  }

  async function onConfirm() {
    if (
      !confirmation
      || !pendingWrite
      || writeBusy
      || saveInFlight.current
      || previewInFlight.current
    ) return;
    if (dataChanged) {
      setConfirmError("配置数据已变化，请取消并刷新后重新编辑。");
      return;
    }
    if (lockedReason) {
      setConfirmError(lockedReason);
      return;
    }
    if (!writeEnabled || !item.writable || !currentItem.writable) {
      setConfirmError("配置写入能力已变化，请取消并刷新后重新编辑。");
      return;
    }
    setConfirmError("");
    saveInFlight.current = true;
    setSaving(true);
    try {
      const result = await writeMutation.mutateAsync({
        ...pendingWrite,
        confirm_token: confirmation.confirm_token,
        confirm_nonce: confirmation.confirm_nonce,
      });
      if ("need_confirm" in result) {
        setConfirmation(result);
      } else {
        setConfirmation(null);
        setPendingWrite(null);
        finish(result);
      }
    } catch (cause) {
      setConfirmError(apiErrorMessage(cause));
    } finally {
      saveInFlight.current = false;
      setSaving(false);
    }
  }

  const draftBool = normalizeBool(draft) === true;
  // M01：长文本/CSV 只渲染 textarea；secret 永远用 input（password/text），
  // 绝不渲染明文 textarea（长度超过 120 的 secret 也一样）。
  const longText = !item.secret
    && (item.kind === "csv" || (item.max_len ?? 0) > 120);
  const formLocked = !canEdit || busy || confirmation !== null;

  return (
    <>
      <Drawer
        open
        size="wide"
        eyebrow={`SETTING / ${item.scope.toUpperCase()}`}
        title={item.label}
        closeLabel="关闭设置编辑器"
        busy={busy}
        onClose={requestClose}
      >
        <div className={styles.form}>
          <div className={styles.identity}>
            <code>{item.key}</code>
            <span>{item.group}</span>
          </div>
          <p className={styles.description}>{item.description || "暂无说明。"}</p>

          {!writeEnabled ? (
            <Alert tone="warning" title="写面当前关闭">当前部署未开启配置写面，只能查看。</Alert>
          ) : null}
          {lockedReason ? (
            <Alert tone="warning" title="功能簇当前关闭">{lockedReason}</Alert>
          ) : null}
          {writeEnabled && !lockedReason && !item.writable && !dataChanged ? (
            <Alert tone="warning" title="只读设置">该项当前不可写，可查看来源与默认值。</Alert>
          ) : null}
          {dataChanged ? (
            <Alert tone="warning" title="数据已变化">
              配置已在其他会话更新。请刷新后重新打开编辑器并编辑；当前草稿与确认不会用于新版本。
            </Alert>
          ) : null}
          {item.legacy ? (
            <Alert tone="info" title="兼容配置">Provider 模式启用时，此项不会回显旧值；新配置请到“模型与检索”维护。</Alert>
          ) : null}
          {error ? <Alert tone="danger" title="操作未完成">{error}</Alert> : null}

          <dl className={styles.meta}>
            <div>
              <dt>当前值</dt>
              <dd><SecretValue value={item.value} secret={item.secret} isSet={item.is_set} /></dd>
            </div>
            <div><dt>默认值</dt><dd>{item.secret ? "不提供" : valueText(item.default, item.kind)}</dd></div>
            <div><dt>来源</dt><dd>{item.scope === "env" ? ".env" : "config.yaml"}</dd></div>
            <div><dt>生效时机</dt><dd>{item.live ? "保存后即时生效" : "重启后生效"}</dd></div>
            <div><dt>风险</dt><dd>{item.risk || "未标注"}</dd></div>
            <div><dt>版本</dt><dd><code>{item.rev || "—"}</code></dd></div>
            {item.cluster ? <div><dt>功能簇</dt><dd>{item.cluster}</dd></div> : null}
          </dl>

          {item.warning ? <Alert tone="warning" title="写入影响">{item.warning}</Alert> : null}

          <fieldset className={styles.fieldset} disabled={formLocked}>
            <legend>修改值</legend>
            {item.kind === "bool" ? (
              <label className={styles.switchRow}>
                <input
                  type="checkbox"
                  checked={clear ? false : draftBool}
                  onChange={(event) => changeDraft(event.target.checked ? "true" : "false")}
                />
                <span>{!clear && draftBool ? "开启" : "关闭"}</span>
              </label>
            ) : longText ? (
              <label className={styles.field}>
                <span>新值</span>
                <textarea
                  className={styles.textarea}
                  value={clear ? "" : draft}
                  onChange={(event) => changeDraft(event.target.value)}
                  rows={5}
                  maxLength={item.max_len ?? undefined}
                  aria-label="新值"
                />
              </label>
            ) : (
              <label className={styles.field}>
                <span>{item.secret ? "新的 secret 值" : "新值"}</span>
                <input
                  type={item.secret && !showSecret ? "password" : "text"}
                  value={clear ? "" : draft}
                  onChange={(event) => changeDraft(event.target.value)}
                  placeholder={item.secret ? "留空表示不修改" : "未设置"}
                  autoComplete="off"
                  spellCheck={false}
                  inputMode={item.kind === "int" || item.kind === "float" ? "decimal" : undefined}
                  list={item.options.length ? listId : undefined}
                  min={item.min ?? undefined}
                  max={item.max ?? undefined}
                  maxLength={item.max_len ?? undefined}
                />
                {item.options.length ? (
                  <datalist id={listId}>
                    {item.options.map((option) => <option key={option} value={option} />)}
                  </datalist>
                ) : null}
              </label>
            )}

            {item.secret ? (
              <div className={styles.secretActions}>
                <label>
                  <input
                    type="checkbox"
                    checked={showSecret}
                    onChange={(event) => setShowSecret(event.target.checked)}
                  />
                  显示输入内容
                </label>
                <span>留空不会修改已保存的值。</span>
              </div>
            ) : null}

            {item.can_clear ? (
              <label className={styles.clearRow}>
                <input
                  type="checkbox"
                  checked={clear}
                  onChange={(event) => toggleClear(event.target.checked)}
                />
                保存时清除此值
              </label>
            ) : null}
          </fieldset>

          {preview ? (
            <section className={styles.preview} aria-label="写入预览">
              <h3>写入预览</h3>
              <dl className={styles.meta}>
                <div><dt>文件中的当前值</dt><dd><SecretValue value={preview.current_file} secret={item.secret} /></dd></div>
                <div><dt>运行时当前值</dt><dd><SecretValue value={preview.current_runtime} secret={item.secret} /></dd></div>
                <div><dt>即将写入</dt><dd><SecretValue value={preview.new_value} secret={item.secret} clear={preview.clear} /></dd></div>
                <div><dt>生效时机</dt><dd>{preview.effective === "live" ? "即时生效" : "重启后生效"}</dd></div>
              </dl>
            </section>
          ) : null}

          <div className={styles.actions}>
            <Button type="button" variant="ghost" onClick={requestClose} disabled={busy}>取消</Button>
            <Button type="button" variant="secondary" onClick={onPreview} disabled={!canSave() || previewPending}>
              {previewPending ? <Spinner label="正在预览" /> : null}
              预览变更
            </Button>
            <Button type="button" variant="primary" onClick={onSave} disabled={!canSave()}>
              {writeBusy ? <Spinner label="正在保存" /> : null}
              保存修改
            </Button>
          </div>
        </div>
      </Drawer>

      <ConfirmDialog
        open={discardOpen}
        title="放弃未保存修改？"
        summary="编辑器中的内容尚未写入配置。"
        confirmLabel="放弃修改"
        tone="danger"
        onCancel={() => setDiscardOpen(false)}
        onConfirm={onClose}
      >
        <p className={styles.confirmText}>关闭后需要重新打开并填写。</p>
      </ConfirmDialog>

      <ConfirmDialog
        open={confirmation !== null}
        title="确认写入配置"
        summary={
          confirmation?.clear
            ? `即将清除 ${item.key}（恢复未设置）。请核对当前值。`
            : `即将修改 ${item.key}。请核对旧值与新值。`
        }
        confirmLabel={confirmation?.clear ? "确认清除" : "确认写入"}
        tone={item.risk === "high" ? "danger" : "primary"}
        busy={writeBusy}
        error={confirmError}
        warning={confirmationBlock || confirmation?.warning || item.warning}
        onCancel={cancelConfirmation}
        onConfirm={onConfirm}
      >
        {confirmation ? (
          <dl className={styles.diff}>
            <div><dt>当前值</dt><dd><SecretValue value={confirmation.old} secret={confirmation.secret} /></dd></div>
            <div><dt>新值</dt><dd><SecretValue value={confirmation.new} secret={confirmation.secret} clear={confirmation.clear} /></dd></div>
            <div><dt>生效时机</dt><dd>{confirmation.effective === "live" ? "保存后即时生效" : "重启后生效"}</dd></div>
            <div><dt>确认有效期</dt><dd>{confirmation.expires_in} 秒</dd></div>
          </dl>
        ) : null}
      </ConfirmDialog>
    </>
  );
}
