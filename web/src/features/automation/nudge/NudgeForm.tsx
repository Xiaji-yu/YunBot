import { useId, useState, type FormEvent } from "react";
import { Alert } from "../../../components/Alert";
import { Button } from "../../../components/Button";
import { ConfirmDialog } from "../../../components/ConfirmDialog";
import { Drawer } from "../../../components/Drawer";
import { Spinner } from "../../../components/Spinner";
import { useUnsavedChangesGuard } from "../../../lib/navigationGuard";
import type {
  NudgeConfig,
  NudgeConfigPayload,
} from "./types";
import styles from "./NudgeForm.module.css";

type FieldKind = "bool" | "text" | "lines" | "int" | "float";

interface NudgeFieldDef {
  key: keyof NudgeConfig & string;
  label: string;
  kind: FieldKind;
  min?: number;
  max?: number;
  maxItems?: number;
  maxItemLen?: number;
}

interface NudgeGroupDef {
  id: string;
  title: string;
  description: string;
  fields: NudgeFieldDef[];
}

export const NUDGE_GROUPS: NudgeGroupDef[] = [
  {
    id: "basic",
    title: "基础与目标",
    description: "打开总开关并配置至少一个 private:<QQ号> 目标；未启用不会主动发消息。",
    fields: [
      { key: "enabled", label: "总开关", kind: "bool" },
      { key: "targets", label: "目标（private:QQ，每行一个）", kind: "lines" },
      { key: "nickname", label: "称呼（留空=从长期事实取）", kind: "text" },
    ],
  },
  {
    id: "schedule",
    title: "静默与发送节奏",
    description: "静默、晚睡、活跃保护、条数预算与检查间隔。",
    fields: [
      { key: "quiet_start", label: "静默开始", kind: "text" },
      { key: "quiet_end", label: "静默结束", kind: "text" },
      { key: "late_night_after", label: "晚睡判定时刻", kind: "text" },
      { key: "late_night_extra_seconds", label: "晚睡保护（秒）", kind: "int", min: 0, max: 86400 },
      { key: "min_idle_seconds", label: "活跃保护（秒）", kind: "int", min: 0, max: 86400 },
      { key: "first_min_seconds", label: "首条最小间隔（秒）", kind: "int", min: 60, max: 2592000 },
      { key: "first_max_seconds", label: "首条最大间隔（秒）", kind: "int", min: 60, max: 2592000 },
      { key: "second_delay_seconds", label: "第二条间隔（秒）", kind: "int", min: 3600, max: 2592000 },
      { key: "goodbye_after_days", label: "第几天告别", kind: "int", min: 1, max: 365 },
      { key: "max_unanswered", label: "未回复上限", kind: "int", min: 1, max: 10 },
      { key: "busy_pause_seconds", label: "「在忙」暂停（秒）", kind: "int", min: 0, max: 2592000 },
      { key: "daily_cap_normal", label: "每日普通条数", kind: "int", min: 0, max: 50 },
      { key: "max_daily_total", label: "每日总上限", kind: "int", min: 1, max: 50 },
      { key: "max_chars", label: "正文字数上限", kind: "int", min: 10, max: 500 },
      { key: "tick_seconds", label: "检查间隔（秒）", kind: "int", min: 30, max: 86400 },
    ],
  },
  {
    id: "hot",
    title: "热点监测",
    description: "热点轮询、关键词、分数线与去重参数。",
    fields: [
      { key: "hot_topics", label: "热点监测", kind: "bool" },
      { key: "hot_poll_hours", label: "热点轮询间隔（小时）", kind: "int", min: 1, max: 24 },
      { key: "hot_tech_queries", label: "科技关键词（每行一个）", kind: "lines", maxItems: 20, maxItemLen: 40 },
      { key: "hot_general_queries", label: "综合关键词（每行一个）", kind: "lines", maxItems: 20, maxItemLen: 40 },
      { key: "hot_domain_terms", label: "领域词（每行一个）", kind: "lines", maxItems: 40, maxItemLen: 40 },
      { key: "hot_major_terms", label: "重大词（每行一个）", kind: "lines", maxItems: 40, maxItemLen: 40 },
      { key: "hot_banned_terms", label: "禁区词（每行一个）", kind: "lines", maxItems: 60, maxItemLen: 40 },
      { key: "hot_source_blacklist", label: "来源黑名单（每行一个）", kind: "lines", maxItems: 40, maxItemLen: 80 },
      { key: "hot_break_score", label: "爆点分数线", kind: "int", min: 1, max: 10 },
      { key: "hot_candidate_score", label: "候选分数线", kind: "int", min: 1, max: 10 },
      { key: "hot_override_score", label: "破例分数线", kind: "int", min: 1, max: 10 },
      { key: "breaking_override_cap", label: "破例后总上限", kind: "int", min: 1, max: 20 },
      { key: "hot_candidate_ttl_hours", label: "候选留存（小时）", kind: "int", min: 1, max: 72 },
      { key: "hot_dedupe_days", label: "话题去重（天）", kind: "int", min: 1, max: 3650 },
      { key: "hot_break_dedupe_hours", label: "爆点去重（小时）", kind: "int", min: 1, max: 720 },
      { key: "hot_max_results", label: "单次检索条数", kind: "int", min: 1, max: 20 },
      { key: "hot_max_polls_per_day", label: "每日轮询上限", kind: "int", min: 1, max: 200 },
      { key: "hot_tech_weight", label: "科技周权重", kind: "float", min: 0, max: 1 },
      { key: "hot_general_weight", label: "综合周权重", kind: "float", min: 0, max: 1 },
    ],
  },
  {
    id: "events",
    title: "记忆事件",
    description: "事件前瞻、事件池与追问参数。",
    fields: [
      { key: "memory_events", label: "记忆事件", kind: "bool" },
      { key: "event_lookahead_days", label: "事件前瞻（天）", kind: "int", min: 1, max: 365 },
      { key: "event_max_pending", label: "事件池上限", kind: "int", min: 1, max: 100 },
      { key: "event_followup_hours", label: "事件追问间隔（小时）", kind: "int", min: 0, max: 168 },
      { key: "event_words", label: "事件词（每行一个）", kind: "lines", maxItems: 60, maxItemLen: 12 },
    ],
  },
];

const NUDGE_FIELDS: NudgeFieldDef[] = NUDGE_GROUPS.flatMap((group) => group.fields);

const TARGET_RE = /^private:[0-9]{5,12}$/;
const TIME_RE = /^([01]?\d|2[0-3]):([0-5]\d)$/;
const FLOAT_RE = /^(?:0(?:\.\d+)?|1(?:\.0+)?|\.\d+)$/;

export type NudgeFormValues = Record<string, string | boolean>;

export function createNudgeFormValues(config: NudgeConfig): NudgeFormValues {
  const values: NudgeFormValues = {};
  for (const field of NUDGE_FIELDS) {
    const raw = (config as unknown as Record<string, unknown>)[field.key];
    if (field.kind === "bool") {
      values[field.key] = Boolean(raw);
    } else if (field.kind === "lines") {
      values[field.key] = Array.isArray(raw) ? raw.join("\n") : typeof raw === "string" ? raw : "";
    } else {
      values[field.key] = raw === null || raw === undefined ? "" : String(raw);
    }
  }
  return values;
}

function splitLines(raw: string | boolean | undefined): string[] {
  return String(raw ?? "")
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
}

export function collectNudgeConfig(values: NudgeFormValues): NudgeConfigPayload {
  const payload: Record<string, unknown> = {};
  for (const field of NUDGE_FIELDS) {
    const raw = values[field.key];
    if (field.kind === "bool") {
      payload[field.key] = Boolean(raw);
      continue;
    }
    if (field.kind === "lines") {
      const items = splitLines(raw);
      if (field.key === "targets") {
        if (!items.length) throw new Error("目标不能为空：至少配一个 private:<5–12位QQ号>");
        for (const item of items) {
          if (!TARGET_RE.test(item)) {
            throw new Error(`${field.label}格式错误：应为 private:<5–12位QQ号>，收到「${item}」`);
          }
        }
        payload[field.key] = Array.from(new Set(items));
      } else {
        if (field.maxItems !== undefined && items.length > field.maxItems) {
          throw new Error(`${field.label}最多 ${field.maxItems} 项`);
        }
        if (field.maxItemLen !== undefined) {
          const tooLong = items.find((item) => item.length > field.maxItemLen!);
          if (tooLong !== undefined) {
            throw new Error(`${field.label}每项最多 ${field.maxItemLen} 字，收到「${tooLong.slice(0, 20)}」`);
          }
        }
        payload[field.key] = items;
      }
      continue;
    }

    const text = String(raw ?? "").trim();
    if (field.kind === "int") {
      if (!/^[+-]?\d+$/.test(text)) throw new Error(`${field.label}应为整数`);
      const value = Number(text);
      if (!Number.isSafeInteger(value)) throw new Error(`${field.label}超出可表示范围`);
      if (value < (field.min ?? 0) || value > (field.max ?? 0)) {
        throw new Error(`${field.label}应为 ${field.min}–${field.max} 的整数`);
      }
      payload[field.key] = value;
      continue;
    }
    if (field.kind === "float") {
      if (!FLOAT_RE.test(text)) {
        throw new Error(`${field.label}应为 ${field.min}–${field.max} 之间的小数`);
      }
      const value = Number(text);
      if (!Number.isFinite(value) || value < (field.min ?? 0) || value > (field.max ?? 1)) {
        throw new Error(`${field.label}应为 ${field.min}–${field.max} 之间的小数`);
      }
      payload[field.key] = value;
      continue;
    }

    if (field.key === "quiet_start" || field.key === "quiet_end" || field.key === "late_night_after") {
      const match = TIME_RE.exec(text);
      if (!match) throw new Error(`${field.label}应为 HH:MM（24 小时制）`);
      payload[field.key] = `${match[1].padStart(2, "0")}:${match[2]}`;
      continue;
    }
    if (field.key === "nickname") {
      if (text.length > 12) throw new Error("称呼最多 12 个字");
      payload[field.key] = text;
      continue;
    }
    payload[field.key] = text;
  }

  const firstMin = Number(payload.first_min_seconds);
  const firstMax = Number(payload.first_max_seconds);
  if (firstMax < firstMin) throw new Error("首条最大间隔不能小于首条最小间隔");
  const candidate = Number(payload.hot_candidate_score);
  const breakScore = Number(payload.hot_break_score);
  if (candidate > breakScore) throw new Error("候选分数线不能高于爆点分数线");

  return payload as NudgeConfigPayload;
}

export function collectChangedNudgeConfig(
  full: NudgeConfigPayload,
  values: NudgeFormValues,
  initialValues: NudgeFormValues,
): NudgeConfigPayload {
  const changed: Record<string, unknown> = {};
  const fullRecord = full as Record<string, unknown>;
  for (const field of NUDGE_FIELDS) {
    const before = initialValues[field.key];
    const after = values[field.key];
    let same: boolean;
    if (field.kind === "bool") {
      same = Boolean(before) === Boolean(after);
    } else if (field.kind === "lines") {
      same = splitLines(before).join("\n") === splitLines(after).join("\n");
    } else {
      same = String(before ?? "").trim() === String(after ?? "").trim();
    }
    if (!same) changed[field.key] = fullRecord[field.key];
  }
  return changed as NudgeConfigPayload;
}

function fieldHint(field: NudgeFieldDef): string {
  if (field.key === "targets") {
    return "每行一个 private:<5–12位QQ号>；仅支持私聊目标，至少一个，重复项会合并。";
  }
  if (field.key === "quiet_start" || field.key === "quiet_end" || field.key === "late_night_after") {
    return "格式 HH:MM（24 小时制），例如 23:00。";
  }
  if (field.key === "nickname") return "留空时从长期事实取；最多 12 个字。";
  if (field.kind === "int") return `范围 ${field.min}–${field.max} 的整数。`;
  if (field.kind === "float") return `范围 ${field.min}–${field.max} 之间的小数（0–1）。`;
  if (field.kind === "lines") {
    return `每行一项；最多 ${field.maxItems} 项，每项最多 ${field.maxItemLen} 字。`;
  }
  return "";
}

export function NudgeForm({
  config,
  busy,
  error,
  targetsLocked = false,
  submitDisabled = false,
  onClose,
  onSubmit,
}: {
  config: NudgeConfig;
  busy: boolean;
  error: string;
  targetsLocked?: boolean;
  submitDisabled?: boolean;
  onClose: () => void;
  onSubmit: (config: NudgeConfigPayload) => void;
}) {
  const idPrefix = useId();
  const [initialValues] = useState<NudgeFormValues>(() => createNudgeFormValues(config));
  const [values, setValues] = useState<NudgeFormValues>(() => ({ ...initialValues }));
  const [localError, setLocalError] = useState("");
  const [discardOpen, setDiscardOpen] = useState(false);
  const [initialSnapshot] = useState(() => JSON.stringify(initialValues));
  const dirty = JSON.stringify(values) !== initialSnapshot;

  useUnsavedChangesGuard(dirty);

  function setField(key: string, value: string | boolean) {
    setValues((prev) => ({ ...prev, [key]: value }));
  }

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
    if (busy || submitDisabled) return;
    setLocalError("");
    try {
      const full = collectNudgeConfig(values);
      onSubmit(collectChangedNudgeConfig(full, values, initialValues));
    } catch (cause) {
      setLocalError(cause instanceof Error ? cause.message : "表单校验失败");
    }
  }

  const shownError = localError || error;

  return (
    <>
      <Drawer
        open
        title="编辑主动联系配置"
        eyebrow="NUDGE / CONFIG"
        size="wide"
        closeLabel="关闭配置表单"
        busy={busy}
        onClose={requestClose}
      >
        <form className={styles.form} onSubmit={submit} noValidate>
          <Alert tone="info" title="保存与生效">
            保存后下一次 tick 生效，修改前会自动备份（最多保留最近 10 份）。保存配置不等于发送消息；手动试发会真实投递。
          </Alert>
          {shownError ? <Alert tone="danger" title="无法保存">{shownError}</Alert> : null}

          <fieldset className={styles.fields} disabled={busy}>
          {NUDGE_GROUPS.map((group) => {
            const headingId = `${idPrefix}-${group.id}`;
            return (
              <section key={group.id} className={styles.group} aria-labelledby={headingId}>
                <div className={styles.groupHeading}>
                  <h3 id={headingId}>{group.title}</h3>
                  <p>{group.description}</p>
                </div>
                <div className={styles.grid}>
                  {group.fields.map((field) => {
                    const inputId = `${idPrefix}-${field.key}`;
                    const hintId = `${inputId}-hint`;
                    const hint = fieldHint(field);
                    const raw = values[field.key];
                    if (field.kind === "bool") {
                      return (
                        <label key={field.key} className={`${styles.check} ${styles.checkCard}`}>
                          <input
                            id={inputId}
                            type="checkbox"
                            checked={Boolean(raw)}
                            onChange={(event) => setField(field.key, event.target.checked)}
                          />
                          <span>{field.label}</span>
                        </label>
                      );
                    }
                    const text = typeof raw === "string" ? raw : "";
                    if (field.kind === "lines") {
                      return (
                        <div key={field.key} className={`${styles.field} ${styles.full}`}>
                          <label htmlFor={inputId}>{field.label}</label>
                          <textarea
                            id={inputId}
                            className="mono"
                            rows={field.key === "targets" ? 3 : 2}
                            aria-describedby={hint ? hintId : undefined}
                            value={text}
                            disabled={field.key === "targets" && targetsLocked}
                            onChange={(event) => setField(field.key, event.target.value)}
                          />
                          {hint ? <small id={hintId}>{hint}</small> : null}
                        </div>
                      );
                    }
                    return (
                      <div key={field.key} className={styles.field}>
                        <label htmlFor={inputId}>{field.label}</label>
                        <input
                          id={inputId}
                          type="text"
                          inputMode={
                            field.kind === "int"
                              ? "numeric"
                              : field.kind === "float"
                                ? "decimal"
                                : undefined
                          }
                          className={field.kind === "int" || field.kind === "float" ? "mono" : undefined}
                          aria-describedby={hint ? hintId : undefined}
                          value={text}
                          onChange={(event) => setField(field.key, event.target.value)}
                        />
                        {hint ? <small id={hintId}>{hint}</small> : null}
                      </div>
                    );
                  })}
                </div>
              </section>
            );
          })}
          </fieldset>

          <div className={styles.actions}>
            <Button type="button" variant="ghost" onClick={requestClose} disabled={busy}>
              取消
            </Button>
            <Button type="submit" variant="primary" disabled={busy || submitDisabled}>
              {busy ? <Spinner label="正在校验配置" /> : null}
              {busy ? "正在校验…" : "预览并保存"}
            </Button>
          </div>
        </form>
      </Drawer>

      <ConfirmDialog
        open={discardOpen}
        title="放弃未保存的修改"
        summary="关闭后，本次编辑的主动联系配置不会保存。"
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
