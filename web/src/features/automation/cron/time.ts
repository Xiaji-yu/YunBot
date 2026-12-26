// 后端通过 /api/cron 的 default_tz 与任务/预览的 tz 返回时区；这里仅作
// API 缺失时的浏览器本地回退，不再硬编码 Asia/Shanghai 参与校验（M32）。
export const CRON_DEFAULT_TIME_ZONE =
  Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";

function resolveTimeZone(timeZone?: string | null): string {
  if (!timeZone) return CRON_DEFAULT_TIME_ZONE;
  try {
    new Intl.DateTimeFormat("zh-CN", { timeZone }).format(new Date(0));
    return timeZone;
  } catch {
    return CRON_DEFAULT_TIME_ZONE;
  }
}

function dateParts(ms: number, timeZone?: string | null) {
  const parts = new Intl.DateTimeFormat("zh-CN", {
    timeZone: resolveTimeZone(timeZone),
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).formatToParts(new Date(ms));
  const value = (type: Intl.DateTimeFormatPartTypes) =>
    parts.find((part) => part.type === type)?.value ?? "";
  return {
    date: `${value("year")}-${value("month")}-${value("day")}`,
    time: `${value("hour")}:${value("minute")}`,
  };
}

export function cronTimeZoneLabel(timeZone?: string | null): string {
  const resolved = resolveTimeZone(timeZone);
  return timeZone ? resolved : `${resolved}（API 未返回，使用本地时区）`;
}

export function formatCronTimestamp(ms?: number | null, timeZone?: string | null): string {
  if (ms === null || ms === undefined || ms === 0) return "—";
  const date = new Date(ms);
  if (Number.isNaN(date.getTime())) return "—";
  const parts = dateParts(ms, timeZone);
  return `${parts.date} ${parts.time}（${resolveTimeZone(timeZone)}）`;
}

export function formatCronSeconds(seconds?: number | null, timeZone?: string | null): string {
  if (seconds === null || seconds === undefined || seconds === 0) return "—";
  const ms = seconds > 1_000_000_000_000 ? seconds : seconds * 1000;
  return formatCronTimestamp(ms, timeZone);
}

export function cronDateTimeFromMs(ms?: number | null, timeZone?: string | null) {
  if (ms === null || ms === undefined || ms === 0) return null;
  const date = new Date(ms);
  if (Number.isNaN(date.getTime())) return null;
  return dateParts(ms, timeZone);
}
