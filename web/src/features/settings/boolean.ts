/** Env boolean normalization shared by settings/speech views (M02: "1"/"0"). */
export function normalizeBool(value: unknown): boolean | null {
  if (typeof value === "boolean") return value;
  if (value === null || value === undefined) return null;
  const text = String(value).trim().toLowerCase();
  if (text === "1" || text === "true" || text === "yes" || text === "on") {
    return true;
  }
  if (text === "0" || text === "false" || text === "no" || text === "off") {
    return false;
  }
  return null;
}
