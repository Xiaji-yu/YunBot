import { useId, useState, type FormEvent } from "react";
import { Alert } from "../../../components/Alert";
import { Button } from "../../../components/Button";
import { ConfirmDialog } from "../../../components/ConfirmDialog";
import { Drawer } from "../../../components/Drawer";
import { Spinner } from "../../../components/Spinner";
import { useUnsavedChangesGuard } from "../../../lib/navigationGuard";
import type {
  CronAgentTurnDetail,
  CronFreq,
  CronKind,
  CronListData,
  CronPayload,
  CronReminderDetail,
} from "./types";
import { cronDateTimeFromMs } from "./time";
import styles from "./CronForm.module.css";

export interface CronFormModel {
  id: string;
  kind: CronKind;
  name: string;
  freq: CronFreq;
  time: string;
  date: string;
  weekdays: number[];
  day: string;
  cron: string;
  message: string;
  targets: string;
  trusted: boolean;
  owner: string;
  ownerKnown: boolean;
  enabled: boolean;
  deleteAfterRun: boolean;
  onceAtMs: number | null;
  tz: string;
  tzKnown: boolean;
  revision: string;
  revisionKnown: boolean;
  redactedParams: string[];
}

export interface CronEditorState {
  key: string;
  mode: "create" | "edit";
  initial: CronFormModel;
}

const FREQ_OPTIONS: Array<[CronFreq, string]> = [
  ["once", "一次"],
  ["daily", "每天"],
  ["weekly", "每周指定星期"],
  ["weekdays", "工作日（周一至周五）"],
  ["weekends", "周末（周六日）"],
  ["odd", "单日（日期奇数）"],
  ["even", "双日（日期偶数）"],
  ["monthly", "每月指定日期"],
];

const WEEKDAY_NAMES = ["一", "二", "三", "四", "五", "六", "日"];
const TARGET_RE = /^(private|group):[0-9]{5,12}$/;
const TIME_RE = /^([01]?\d|2[0-3]):[0-5]\d$/;

function redactedParamPaths(value: unknown, prefix = ""): string[] {
  if (value === "[redacted]") return [prefix || "params"];
  if (Array.isArray(value)) {
    return value.flatMap((item, index) => redactedParamPaths(item, `${prefix}[${index}]`));
  }
  if (value && typeof value === "object") {
    return Object.entries(value as Record<string, unknown>).flatMap(([key, item]) =>
      redactedParamPaths(item, prefix ? `${prefix}.${key}` : key),
    );
  }
  return [];
}

export function createCronFormState(data: CronListData): CronFormModel {
  const owner = data.default_owner || "";
  const initialTarget = owner ? `private:${owner}` : "";
  return {
    id: "",
    kind: "agent_turn",
    name: "",
    freq: "daily",
    time: "09:00",
    date: "",
    weekdays: [0, 1, 2, 3, 4],
    day: "1",
    cron: "",
    message: "",
    targets: initialTarget,
    trusted: false,
    owner,
    ownerKnown: true,
    enabled: true,
    deleteAfterRun: false,
    onceAtMs: null,
    tz: data.default_tz || "",
    tzKnown: true,
    revision: "",
    revisionKnown: true,
    redactedParams: [],
  };
}

export function editCronJobState(job: CronAgentTurnDetail): CronFormModel {
  const targets = job.targets && job.targets.length ? job.targets : [job.to];
  return {
    id: job.id,
    kind: "agent_turn",
    name: job.name,
    freq: "custom",
    time: "09:00",
    date: "",
    weekdays: [0, 1, 2, 3, 4],
    day: "1",
    cron: job.cron || "",
    message: job.message || "",
    targets: targets.filter(Boolean).join("\n"),
    trusted: Boolean(job.trusted),
    owner: job.owner ?? "",
    ownerKnown: job.owner !== undefined && job.owner !== null,
    enabled: Boolean(job.enabled),
    deleteAfterRun: Boolean(job.delete_after_run),
    onceAtMs: job.once_at_ms ?? null,
    tz: job.tz ?? "",
    tzKnown: Boolean(job.tz),
    revision: job.revision ?? "",
    revisionKnown: Boolean(job.revision),
    redactedParams: [],
  };
}

export function editReminderState(reminder: CronReminderDetail): CronFormModel {
  const once = reminder.schedule_kind !== "cron";
  const next = cronDateTimeFromMs(
    reminder.once_at_ms || (reminder.next_run && reminder.next_run > 1_000_000_000_000
      ? reminder.next_run
      : reminder.next_run ? reminder.next_run * 1000 : null),
    reminder.tz,
  );
  const owner = reminder.owner ?? "";
  const targets = reminder.targets?.length ? reminder.targets : [reminder.target];
  return {
    id: String(reminder.id),
    kind: "reminder",
    name: reminder.name || "提醒",
    freq: once ? "once" : "custom",
    time: next?.time ?? "09:00",
    date: next?.date ?? "",
    weekdays: [0, 1, 2, 3, 4],
    day: "1",
    cron: reminder.cron || "",
    message: reminder.message || "",
    targets: targets.filter(Boolean).join("\n"),
    trusted: false,
    owner,
    ownerKnown: reminder.owner !== undefined && reminder.owner !== null,
    enabled: true,
    deleteAfterRun: once,
    onceAtMs: reminder.once_at_ms ?? null,
    tz: reminder.tz ?? "",
    tzKnown: Boolean(reminder.tz),
    revision: reminder.revision ?? "",
    revisionKnown: Boolean(reminder.revision),
    redactedParams: redactedParamPaths(reminder.params),
  };
}

function draftSummary(model: CronFormModel): string {
  const kindLabel = model.kind === "reminder" ? "提醒（固定文本，不走 LLM）" : "自主任务";
  let schedule: string;
  if (model.freq === "custom") {
    schedule = `自定义 cron ${model.cron.trim() || "（未填写）"}`;
  } else if (model.freq === "once") {
    schedule = `一次性 ${model.date || "（未选日期）"} ${model.time || "（未选时间）"}，跑完自动停用`;
  } else if (model.freq === "weekly") {
    const days = model.weekdays.length
      ? [...model.weekdays].sort((a, b) => a - b).map((d) => `周${WEEKDAY_NAMES[d]}`).join("、")
      : "（未选择星期）";
    schedule = `每周 ${days} ${model.time || "（未选时间）"}`;
  } else if (model.freq === "monthly") {
    schedule = `每月 ${model.day || "（未填）"} 号 ${model.time || "（未选时间）"}`;
  } else {
    const label = FREQ_OPTIONS.find(([value]) => value === model.freq)?.[1] ?? model.freq;
    schedule = `${label} ${model.time || "（未选时间）"}`;
  }
  const targets = model.targets
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  const targetText = targets.length ? `${targets.length} 个目标` : "未填写目标";
  const stateText = model.enabled ? "保存后启用" : "保存为停用";
  return `${kindLabel} · ${schedule} · ${targetText} · ${stateText}${model.trusted ? " · trusted 超管权限" : ""}${model.id ? ` · tz ${model.tz || "未知"} · revision ${model.revision || "未知"}` : ""}`;
}

function collectPayload(
  model: CronFormModel,
  data: CronListData,
  initial: CronFormModel,
): CronPayload {
  const name = model.name.trim();
  if (!name) throw new Error("任务名称不能为空");
  if (name.length > 40) throw new Error("任务名称长度应为 1–40 字");
  if (!model.ownerKnown) {
    throw new Error("API 未返回 owner，无法安全保存，已阻止用默认身份覆盖原值。");
  }
  if (model.id && !model.revisionKnown) {
    throw new Error("API 未返回 revision，无法安全保存，已阻止覆盖已被其他会话修改的任务。");
  }
  if (model.id && !model.tzKnown) {
    throw new Error("API 未返回 tz，无法安全保存，已阻止用默认时区覆盖原任务。");
  }
  if (model.id && model.kind === "agent_turn" && model.deleteAfterRun && (!model.onceAtMs || model.onceAtMs <= 0)) {
    throw new Error("API 未返回有效 once_at_ms，无法安全保存一次性任务。");
  }

  const message = model.message.trim();
  const maxMessage = model.kind === "reminder" ? 200 : 2000;
  if (!message) throw new Error("任务内容不能为空");
  if (message.length > maxMessage) throw new Error(`任务内容最多 ${maxMessage} 字`);

  const rawTargets = model.targets
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  if (!rawTargets.length) throw new Error("至少需要一个推送目标");
  const targets = Array.from(new Set(rawTargets));
  if (model.kind === "agent_turn" && targets.length > 8) throw new Error("自主任务最多 8 个推送目标");
  if (model.kind === "reminder" && targets.length > 1) throw new Error("提醒只支持一个推送目标");
  for (const target of targets) {
    if (!TARGET_RE.test(target)) {
      throw new Error("推送目标格式应为 private:<QQ号> 或 group:<群号>（纯数字）");
    }
  }

  const trusted = model.kind === "reminder" ? false : model.trusted;
  const owner = model.owner.trim();
  if (owner && !/^[0-9]+$/.test(owner)) throw new Error("执行身份 QQ 应为纯数字");
  if (trusted) {
    if (!owner) throw new Error("trusted 任务必须指定执行身份 QQ");
    if (!/^[0-9]+$/.test(owner)) throw new Error("执行身份 QQ 应为纯数字");
    if (!data.superusers.includes(owner)) {
      throw new Error("执行身份必须是 SUPERUSERS 中的 QQ 号");
    }
  }
  if (model.kind === "reminder" && !owner) {
    throw new Error("提醒需要一个归属管理员（SUPERUSERS 为空）");
  }

  if (model.freq === "custom") {
    if (!model.cron.trim()) throw new Error("自定义 cron 表达式不能为空");
  } else {
    if (!TIME_RE.test(model.time.trim())) throw new Error("时间格式应为 HH:MM（24 小时制）");
  }
  if (model.freq === "once") {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(model.date.trim())) {
      throw new Error("一次性任务需要 YYYY-MM-DD 格式的日期");
    }
    const validationTz = model.tz || data.default_tz || "";
    if (validationTz) {
      const now = cronDateTimeFromMs(Date.now(), validationTz);
      if (now && `${model.date.trim()}T${model.time.trim()}` <= `${now.date}T${now.time}`) {
        throw new Error("一次性任务的时间必须晚于当前时间");
      }
    }
  }
  if (model.freq === "weekly" && model.weekdays.length === 0) {
    throw new Error("每周任务至少要选一天");
  }
  const day = Number(model.day);
  if (model.freq === "monthly" && (!Number.isInteger(day) || day < 1 || day > 31)) {
    throw new Error("每月日期应为 1–31");
  }

  const original = cronDateTimeFromMs(model.onceAtMs, model.tz);
  const tzUnchanged = model.tz === initial.tz;
  const keepInstant = model.freq === 'custom'
    ? tzUnchanged && model.cron.trim() === initial.cron.trim()
    : model.freq === 'once' && tzUnchanged &&
      original?.date === model.date.trim() && original.time === model.time.trim();
  const payload: CronPayload = {
    id: model.id,
    kind: model.kind,
    name,
    freq: model.freq,
    time: model.freq === "custom" ? "" : model.time.trim(),
    date: model.freq === "once" ? model.date.trim() : "",
    weekdays: model.freq === "weekly" ? [...model.weekdays].sort((a, b) => a - b) : [],
    day: model.freq === "monthly" ? day : 0,
    cron: model.freq === "custom" ? model.cron.trim() : "",
    message,
    target: targets[0],
    targets,
    trusted,
    owner,
    enabled: model.kind === "reminder" ? true : model.enabled,
    delete_after_run: model.kind === "reminder" && model.freq === "once" ? true : model.freq === "custom" ? model.deleteAfterRun : false,
    ...(model.id ? { tz: model.tz, revision: model.revision } : {}),
    ...(model.id && model.deleteAfterRun && model.onceAtMs && keepInstant ? { once_at_ms: model.onceAtMs } : {}),
  };
  return payload;
}

function withReminderParams(
  payload: CronPayload,
  model: CronFormModel,
  mode: "keep" | "clear" | "replace",
  rawText: string,
): CronPayload {
  if (model.kind !== "reminder") return payload;
  if (mode === "clear") return { ...payload, params: {} };
  if (mode === "replace") {
    const text = rawText.trim();
    if (!text) throw new Error("替换提醒参数需要填写 JSON 对象");
    let parsed: unknown;
    try {
      parsed = JSON.parse(text);
    } catch {
      throw new Error("提醒参数 JSON 不是合法 JSON");
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      throw new Error("提醒参数必须是 JSON 对象");
    }
    if (redactedParamPaths(parsed).length) {
      throw new Error("提醒参数不能包含 [redacted] 脱敏占位符，请填写完整新值");
    }
    return { ...payload, params: parsed as Record<string, unknown> };
  }
  // keep：省略 params，后端保留既有值（含脱敏凭据）
  return payload;
}

function targetLines(model: CronFormModel) {
  return model.targets
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
}

export function CronForm({
  data,
  editor,
  busy,
  error,
  onClose,
  onSubmit,
}: {
  data: CronListData;
  editor: CronEditorState;
  busy: boolean;
  error: string;
  onClose: () => void;
  onSubmit: (payload: CronPayload) => void;
}) {
  const idPrefix = useId();
  const [model, setModel] = useState<CronFormModel>(editor.initial);
  const [localError, setLocalError] = useState("");
  const [discardOpen, setDiscardOpen] = useState(false);
  const [paramsMode, setParamsMode] = useState<"keep" | "clear" | "replace">("keep");
  const [paramsText, setParamsText] = useState("");
  const [initialSnapshot] = useState(() => JSON.stringify(editor.initial));
  const dirty = JSON.stringify(model) !== initialSnapshot;

  useUnsavedChangesGuard(dirty);

  function requestClose() {
    if (busy) return;
    if (dirty) {
      setDiscardOpen(true);
      return;
    }
    onClose();
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || unsafeRoundTrip) return;
    setLocalError("");
    try {
      const payload = withReminderParams(
        collectPayload(model, data, editor.initial),
        model,
        paramsMode,
        paramsText,
      );
      onSubmit(payload);
    } catch (cause) {
      setLocalError(cause instanceof Error ? cause.message : "表单校验失败");
    }
  }

  const reminder = model.kind === "reminder";
  const freqOptions = editor.mode === "edit"
    ? [...FREQ_OPTIONS, ["custom", "自定义 cron（编辑既有任务）"] as [CronFreq, string]]
    : FREQ_OPTIONS;
  const targets = targetLines(model);
  const shownError = localError || error;
  const ownerMissing = editor.mode === "edit" && !model.ownerKnown;
  const onceMissing = editor.mode === "edit"
    && model.kind === "agent_turn"
    && model.deleteAfterRun
    && (!model.onceAtMs || model.onceAtMs <= 0);
  const revisionMissing = editor.mode === "edit" && !model.revisionKnown;
  const timezoneMissing = editor.mode === "edit" && !model.tzKnown;
  const unsafeRoundTrip = ownerMissing || onceMissing || revisionMissing || timezoneMissing;

  return (
    <>
      <Drawer
        open
        title={editor.mode === "create" ? "新建定时任务" : "编辑定时任务"}
        eyebrow="SCHEDULE /"
        size="wide"
        closeLabel="关闭任务表单"
        busy={busy}
        onClose={requestClose}
      >
        <form className={styles.form} onSubmit={submit} noValidate>
          <Alert tone="info" title="调度摘要">
            {draftSummary(model)}
          </Alert>
          {shownError ? <Alert tone="danger" title="无法保存">{shownError}</Alert> : null}
          {ownerMissing ? (
            <Alert tone="warning" title="执行身份无法安全往返">
              当前 API 未返回 owner，已禁用保存，避免用默认身份覆盖原任务。请刷新或升级后端接口后重试。
            </Alert>
          ) : null}
          {onceMissing ? (
            <Alert tone="warning" title="一次性任务无法安全往返">
              当前 API 未返回 once_at_ms（或值无效），已禁用调度编辑与保存，避免重建一次性任务时丢失绝对执行时间。请刷新或升级后端接口后重试。
            </Alert>
          ) : null}
          {revisionMissing ? (
            <Alert tone="warning" title="任务版本无法安全往返">
              当前详情 API 未返回 revision，已禁用保存，避免覆盖其他会话的修改。请刷新后重试。
            </Alert>
          ) : null}
          {timezoneMissing ? (
            <Alert tone="warning" title="任务时区无法安全往返">
              当前详情 API 未返回有效 tz，已禁用保存，避免用默认时区覆盖原任务。请刷新后重试。
            </Alert>
          ) : null}
          {model.redactedParams.length ? (
            <Alert tone="warning" title="提醒参数含脱敏凭据">
              详情 params 中包含 [redacted]：{model.redactedParams.join("、")}。默认保留原参数（不提交 params），仍可安全编辑其他字段；也可显式清空或替换为新的 JSON。
            </Alert>
          ) : null}

          <fieldset className={styles.fields} disabled={busy}>
          <div className={styles.grid}>
            <label className={styles.field}>
              <span>任务类型</span>
              <select
                id={`${idPrefix}-kind`}
                value={model.kind}
                disabled={editor.mode === "edit" || busy}
                onChange={(event) => {
                  const kind = event.target.value as CronKind;
                  setModel((prev) => ({
                    ...prev,
                    kind,
                    trusted: kind === "reminder" ? false : prev.trusted,
                    enabled: kind === "reminder" ? true : prev.enabled,
                  }));
                }}
              >
                <option value="agent_turn">自主任务（到点跑一轮对话，可调工具）</option>
                <option value="reminder">提醒（固定文本，不走 LLM）</option>
              </select>
              {editor.mode === "edit" ? <small>编辑时任务类型不可更改，避免把既有任务误建成另一类新任务。</small> : null}
            </label>

            <label className={styles.field}>
              <span>任务名称</span>
              <input
                value={model.name}
                maxLength={40}
                onChange={(event) => setModel((prev) => ({ ...prev, name: event.target.value }))}
                placeholder="例如：每日简报"
              />
            </label>

            <label className={styles.field}>
              <span>频率</span>
              <select
                value={model.freq}
                disabled={busy || onceMissing}
                onChange={(event) => setModel((prev) => ({ ...prev, freq: event.target.value as CronFreq }))}
              >
                {freqOptions.map(([value, label]) => (
                  <option key={value} value={value}>{label}</option>
                ))}
              </select>
            </label>

            {model.freq === "once" ? (
              <label className={styles.field}>
                <span>日期</span>
                <input
                  type="date"
                  value={model.date}
                  onChange={(event) => setModel((prev) => ({ ...prev, date: event.target.value }))}
                />
              </label>
            ) : null}

            {model.freq !== "custom" ? (
              <label className={styles.field}>
                <span>时间</span>
                <input
                  type="time"
                  value={model.time}
                  onChange={(event) => setModel((prev) => ({ ...prev, time: event.target.value }))}
                />
              </label>
            ) : null}

            {model.freq === "monthly" ? (
              <label className={styles.field}>
                <span>每月几号</span>
                <input
                  type="number"
                  min={1}
                  max={31}
                  value={model.day}
                  onChange={(event) => setModel((prev) => ({ ...prev, day: event.target.value }))}
                />
              </label>
            ) : null}

            {model.freq === "custom" ? (
              <div className={`${styles.field} ${styles.full}`}>
                <label htmlFor={`${idPrefix}-cron`}>cron 表达式</label>
                <input
                  id={`${idPrefix}-cron`}
                  className="mono"
                  value={model.cron}
                  disabled={busy || onceMissing}
                  onChange={(event) => setModel((prev) => ({ ...prev, cron: event.target.value }))}
                  placeholder="30 14 * * *"
                />
                <small>
                  分 时 日 月 周；星期按 APScheduler 口径：0=周一 … 6=周日。
                  {model.deleteAfterRun ? " 未改期时保留原执行时间；改期按任务时区计算。" : ""}
                </small>
              </div>
            ) : null}
          </div>

          {model.freq === "weekly" ? (
            <fieldset className={styles.weekdays}>
              <legend>星期</legend>
              <div className={styles.weekdayGrid}>
                {WEEKDAY_NAMES.map((label, index) => (
                  <label key={index} className={styles.check}>
                    <input
                      type="checkbox"
                      checked={model.weekdays.includes(index)}
                      onChange={(event) => {
                        setModel((prev) => {
                          const next = new Set(prev.weekdays);
                          if (event.target.checked) next.add(index);
                          else next.delete(index);
                          return { ...prev, weekdays: Array.from(next).sort((a, b) => a - b) };
                        });
                      }}
                    />
                    <span>周{label}</span>
                  </label>
                ))}
              </div>
            </fieldset>
          ) : null}

          <div className={styles.field}>
            <label htmlFor={`${idPrefix}-message`}>任务内容</label>
            <textarea
              id={`${idPrefix}-message`}
              rows={4}
              maxLength={reminder ? 200 : 2000}
              value={model.message}
              onChange={(event) => setModel((prev) => ({ ...prev, message: event.target.value }))}
              placeholder={reminder ? "提醒的固定文本（≤200 字）" : "自主任务的自然语言指令（≤2000 字）"}
            />
            <small>
              {model.message.length}/{reminder ? 200 : 2000} 字
              {reminder ? " · 固定文本，不走 LLM" : " · 到点执行引擎/工具后投递结果"}
            </small>
          </div>

          <div className={styles.field}>
            <label htmlFor={`${idPrefix}-targets`}>推送路由</label>
            <textarea
              id={`${idPrefix}-targets`}
              className="mono"
              rows={3}
              value={model.targets}
              onChange={(event) => setModel((prev) => ({ ...prev, targets: event.target.value }))}
              placeholder="private:123456789"
            />
            <small>
              每行一个目标：private:&lt;QQ号&gt; 或 group:&lt;群号&gt;；自主任务最多 8 个，提醒只能 1 个（当前 {targets.length} 个）。
            </small>
          </div>

          {reminder ? (
            <div className={styles.field}>
              <label htmlFor={`${idPrefix}-params-mode`}>提醒参数（params）</label>
              <select
                id={`${idPrefix}-params-mode`}
                value={paramsMode}
                disabled={busy}
                onChange={(event) => {
                  setParamsMode(event.target.value as "keep" | "clear" | "replace");
                  setParamsText("");
                }}
              >
                <option value="keep">保留原参数（不提交 params）</option>
                <option value="clear">清空参数（提交 {"{}"}）</option>
                <option value="replace">替换为新的 JSON 对象</option>
              </select>
              <small>
                {model.redactedParams.length
                  ? `原参数含脱敏字段：${model.redactedParams.join("、")}；保留模式不会回写占位符。`
                  : "保留模式不发送 params，由后端沿用当前参数；清空会写入空对象。"}
              </small>
              {paramsMode === "replace" ? (
                <textarea
                  aria-label="提醒参数 JSON"
                  className="mono"
                  rows={4}
                  value={paramsText}
                  onChange={(event) => setParamsText(event.target.value)}
                  placeholder='{"note": "keep"}'
                />
              ) : null}
            </div>
          ) : null}

          <label className={styles.check}>
            <input
              type="checkbox"
              checked={model.trusted}
              disabled={reminder}
              onChange={(event) => {
                const checked = event.target.checked;
                setModel((prev) => ({
                  ...prev,
                  trusted: checked,
                  enabled: checked ? false : prev.enabled,
                  owner: checked && !prev.owner ? data.default_owner : prev.owner,
                }));
              }}
            />
            <span>trusted（超管权限执行）</span>
          </label>
          <small className={styles.hint}>
            trusted 可调用 run_shell/db_query 等工具；用户勾选时会先停用，保存后需手动启用。提醒不支持 trusted。
          </small>

          {model.trusted || model.kind === "reminder" || editor.mode === "edit" ? (
            <div className={styles.field}>
              <label htmlFor={`${idPrefix}-owner`}>执行身份 QQ</label>
              <input
                id={`${idPrefix}-owner`}
                className="mono"
                inputMode="numeric"
                value={model.owner}
                disabled={busy || !model.ownerKnown}
                onChange={(event) => setModel((prev) => ({ ...prev, owner: event.target.value }))}
                placeholder={model.ownerKnown ? "SUPERUSERS 里的 QQ" : "API 未返回，禁止覆盖"}
              />
              <small>
                {model.ownerKnown
                  ? `保存时随任务原样往返${model.trusted ? "；trusted 任务必须是 SUPERUSERS 成员" : ""}${data.superusers.length ? `：${data.superusers.join("、")}` : "（当前为空）"}。`
                  : "API 未返回 owner，无法安全往返，已禁用保存。"}
              </small>
            </div>
          ) : null}

          <label className={styles.check}>
            <input
              type="checkbox"
              checked={reminder ? true : model.enabled}
              disabled={reminder || model.trusted}
              onChange={(event) => setModel((prev) => ({ ...prev, enabled: event.target.checked }))}
            />
            <span>保存后立即启用</span>
          </label>
          <small className={styles.hint}>
            {reminder
              ? "提醒只支持启用态，保存后到点投递固定文本。"
              : "保存本身不会发送消息；启用后到点自动执行。trusted 任务保存后需手动启用。"}
          </small>

          </fieldset>

          <div className={styles.actions}>
            <Button type="button" variant="ghost" onClick={requestClose} disabled={busy}>
              取消
            </Button>
            <Button type="submit" variant="primary" disabled={busy || unsafeRoundTrip}>
              {busy ? <Spinner label="正在预览" /> : null}
              {busy ? "正在校验…" : unsafeRoundTrip ? "无法安全保存" : "预览并保存"}
            </Button>
          </div>
        </form>
      </Drawer>

      <ConfirmDialog
        open={discardOpen}
        title="放弃未保存的修改"
        summary="关闭后，本次编辑的任务内容不会保存。"
        confirmLabel="放弃修改"
        tone="danger"
        onCancel={() => setDiscardOpen(false)}
        onConfirm={() => {
          setDiscardOpen(false);
          onClose();
        }}
      />
    </>
  );
}
