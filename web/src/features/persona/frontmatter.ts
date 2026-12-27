/**
 * 旧版 .md 人格文件导入：解析 YAML frontmatter（name/description/default），
 * 仅用于前端预填表单；最终保存仍走后端 `/personas/save` 两段确认与校验。
 *
 * 不引入额外依赖，实现人格文件会用到的可靠 YAML 子集：单/双引号字符串
 * （含转义与续行）、`|` / `>` 多行块标量（含 chomping 与缩进指示）、普通
 * 标量续行与注释。语法错误给出明确中文错误。
 */

export const MAX_IMPORT_BYTES = (20_000 + 500 + 4096) * 4;
export const MAX_DESCRIPTION_CHARS = 500;
export const MAX_BODY_CHARS = 20_000;
export const PERSONA_NAME_RE = /^[A-Za-z0-9_-]+$/;

export interface ImportedPersonaDraft {
  name: string;
  description: string;
  body: string;
  default: boolean;
}

export class PersonaImportError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "PersonaImportError";
  }
}

function charCount(value: string): number {
  return Array.from(value).length;
}

function stripBom(text: string): string {
  return text.charCodeAt(0) === 0xfeff ? text.slice(1) : text;
}

function parseDoubleQuoted(raw: string, startLine: number): { value: string; rest: string } {
  let out = "";
  let index = 1;
  if (raw[0] !== '"') throw new PersonaImportError(`frontmatter 第 ${startLine} 行引号格式错误。`);
  while (index < raw.length) {
    const ch = raw[index];
    if (ch === '"') {
      return { value: out, rest: raw.slice(index + 1) };
    }
    if (ch === "\\") {
      index += 1;
      if (index >= raw.length) {
        throw new PersonaImportError(`frontmatter 第 ${startLine} 行转义序列不完整。`);
      }
      const esc = raw[index];
      const simple: Record<string, string> = {
        '"': '"',
        "\\": "\\",
        "/": "/",
        n: "\n",
        r: "\r",
        t: "\t",
        b: "\b",
        f: "\f",
        "0": "\0",
        " ": " ",
      };
      if (esc in simple) {
        out += simple[esc];
        index += 1;
        continue;
      }
      if (esc === "u" || esc === "x" || esc === "U") {
        const width = esc === "x" ? 2 : esc === "u" ? 4 : 8;
        const hex = raw.slice(index + 1, index + 1 + width);
        if (!new RegExp(`^[0-9a-fA-F]{${width}}$`).test(hex)) {
          throw new PersonaImportError(`frontmatter 第 ${startLine} 行 Unicode 转义格式错误。`);
        }
        const code = Number.parseInt(hex, 16);
        if (code > 0x10ffff) {
          throw new PersonaImportError(`frontmatter 第 ${startLine} 行 Unicode 转义超出范围。`);
        }
        out += String.fromCodePoint(code);
        index += 1 + width;
        continue;
      }
      throw new PersonaImportError(`frontmatter 第 ${startLine} 行包含不支持的转义 \\${esc}。`);
    }
    out += ch;
    index += 1;
  }
  throw new PersonaImportError(`frontmatter 第 ${startLine} 行双引号字符串未闭合。`);
}

function parseSingleQuoted(raw: string, startLine: number): { value: string; rest: string } {
  let out = "";
  let index = 1;
  if (raw[0] !== "'") throw new PersonaImportError(`frontmatter 第 ${startLine} 行引号格式错误。`);
  while (index < raw.length) {
    const ch = raw[index];
    if (ch === "'") {
      if (raw[index + 1] === "'") {
        out += "'";
        index += 2;
        continue;
      }
      return { value: out, rest: raw.slice(index + 1) };
    }
    out += ch;
    index += 1;
  }
  throw new PersonaImportError(`frontmatter 第 ${startLine} 行单引号字符串未闭合。`);
}

function stripPlainComment(value: string): string {
  // YAML 注释需前置空白；普通值内部保留 `#`。
  const match = value.match(/\s+#/);
  return (match ? value.slice(0, match.index) : value).trim();
}

function scalarFromPlain(value: string, lineNo: number): string {
  const trimmed = value.trim();
  if (trimmed.startsWith('"')) {
    const parsed = parseDoubleQuoted(trimmed, lineNo);
    const rest = stripPlainComment(parsed.rest);
    if (rest) throw new PersonaImportError(`frontmatter 第 ${lineNo} 行引号后存在多余内容。`);
    return parsed.value;
  }
  if (trimmed.startsWith("'")) {
    const parsed = parseSingleQuoted(trimmed, lineNo);
    const rest = stripPlainComment(parsed.rest);
    if (rest) throw new PersonaImportError(`frontmatter 第 ${lineNo} 行引号后存在多余内容。`);
    return parsed.value;
  }
  if (trimmed.startsWith("[" ) || trimmed.startsWith("{")) {
    throw new PersonaImportError(`frontmatter 第 ${lineNo} 行不是预期的标量值。`);
  }
  return stripPlainComment(trimmed);
}

function isQuotedClosed(value: string): boolean {
  const trimmed = value.trimStart();
  if (trimmed.startsWith('"')) {
    try {
      parseDoubleQuoted(trimmed, 0);
      return true;
    } catch {
      return false;
    }
  }
  if (trimmed.startsWith("'")) {
    try {
      parseSingleQuoted(trimmed, 0);
      return true;
    } catch {
      return false;
    }
  }
  return true;
}

function parseBool(value: string | undefined): boolean {
  if (value === undefined) return false;
  const normalized = value.trim().toLowerCase();
  return normalized === "true" || normalized === "yes" || normalized === "on" || normalized === "1";
}

function foldBlockLines(lines: string[]): string {
  let out = "";
  let previousText = false;
  for (const line of lines) {
    if (line === "") {
      out += "\n";
      previousText = false;
    } else {
      if (previousText) out += " ";
      out += line;
      previousText = true;
    }
  }
  return out;
}

function parseBlock(
  lines: string[],
  startIndex: number,
  style: "|" | ">",
  chomp: string,
  explicitIndent: number | null,
): { value: string; nextIndex: number } {
  const collected: string[] = [];
  let indent: number | null = explicitIndent;
  let index = startIndex;
  let lastContent = startIndex;
  while (index < lines.length) {
    const line = lines[index];
    if (line.trim() === "") {
      collected.push("");
      index += 1;
      continue;
    }
    const leading = line.length - line.trimStart().length;
    if (indent === null) {
      if (leading === 0) break;
      indent = leading;
    }
    if (leading < indent) break;
    collected.push(line.slice(indent));
    lastContent = index + 1;
    index += 1;
  }
  // 去掉块结束后的尾部空行（保留用于 chomping + 的计数）
  const contentLines = collected.slice(0, lastContent - startIndex);
  const trailingEmpty = collected.slice(lastContent - startIndex);
  let text = style === "|" ? contentLines.join("\n") : foldBlockLines(contentLines);
  if (style === ">" && trailingEmpty.length) text += "\n".repeat(trailingEmpty.length);
  const withNewline = contentLines.length ? `${text}\n` : text;
  if (chomp === "-") return { value: withNewline.replace(/\n+$/, ""), nextIndex: lastContent };
  if (chomp === "+") {
    return {
      value: withNewline + "\n".repeat(trailingEmpty.length),
      nextIndex: index,
    };
  }
  return {
    value: withNewline.replace(/\n+$/, "") === "" ? "" : `${withNewline.replace(/\n+$/, "")}\n`,
    nextIndex: lastContent,
  };
}

function parseFrontmatter(lines: string[]): {
  metadata: Record<string, string>;
  bodyStart: number;
} {
  let end = -1;
  for (let i = 1; i < lines.length; i += 1) {
    if (lines[i].trim() === "---") {
      end = i;
      break;
    }
  }
  if (end === -1) {
    throw new PersonaImportError("frontmatter 缺少结束的 --- 分隔线。");
  }
  const metadata: Record<string, string> = {};
  let index = 1;
  while (index < end) {
    const line = lines[index];
    const lineNo = index + 1;
    if (line.trim() === "" || line.trimStart().startsWith("#")) {
      index += 1;
      continue;
    }
    const leading = line.length - line.trimStart().length;
    if (leading > 0) {
      throw new PersonaImportError(`frontmatter 第 ${lineNo} 行缩进不属于任何键。`);
    }
    const match = line.match(/^([A-Za-z0-9_-]+)\s*:\s*(.*)$/);
    if (!match) {
      throw new PersonaImportError(`frontmatter 第 ${lineNo} 行格式无法解析。`);
    }
    const key = match[1];
    const rawValue = match[2];
    index += 1;

    const blockMatch = rawValue.trim().match(/^([|>])([+-]?)([1-9]?)([+-]?)$/);
    if (blockMatch && !(blockMatch[2] && blockMatch[4])) {
      const style = blockMatch[1] as "|" | ">";
      const chomp = blockMatch[2] || blockMatch[4] || "";
      const explicit = blockMatch[3] ? Number.parseInt(blockMatch[3], 10) : null;
      const block = parseBlock(lines, index, style, chomp, explicit);
      if (key === "name" || key === "description" || key === "default") {
        metadata[key] = block.value;
      }
      index = block.nextIndex;
      continue;
    }

    if (key !== "name" && key !== "description" && key !== "default") {
      // 未知键（tags/author/...）不影响导入；跳过其缩进续行/嵌套块内容。
      while (index < end) {
        const next = lines[index];
        if (next.trim() === "") {
          index += 1;
          continue;
        }
        const nextLead = next.length - next.trimStart().length;
        if (nextLead === 0) break;
        index += 1;
      }
      continue;
    }

    if (rawValue.trim() === "") {
      // 允许空值；若紧跟缩进普通标量续行则折叠读取
      const continuation: string[] = [];
      while (index < end) {
        const next = lines[index];
        if (next.trim() === "") {
          index += 1;
          continue;
        }
        const nextLead = next.length - next.trimStart().length;
        if (nextLead === 0) break;
        continuation.push(next.trim());
        index += 1;
      }
      metadata[key] = continuation.join(" ");
      continue;
    }

    let scalarRaw = rawValue.trim();
    // 引号字符串可跨行（续行折叠为空格）
    if ((scalarRaw.startsWith('"') || scalarRaw.startsWith("'")) && !isQuotedClosed(scalarRaw)) {
      const quote = scalarRaw[0];
      const pieces = [scalarRaw];
      while (index < end && !isQuotedClosed(pieces.join(" "))) {
        const next = lines[index];
        if (next.trim() === "") {
          pieces.push("");
        } else {
          pieces.push(next.trim());
        }
        index += 1;
      }
      if (!isQuotedClosed(pieces.join(" "))) {
        throw new PersonaImportError(`frontmatter 第 ${lineNo} 行${quote === '"' ? "双" : "单"}引号字符串未闭合。`);
      }
      scalarRaw = pieces.join(" ");
    }

    let value = scalarFromPlain(scalarRaw, lineNo);
    // 普通标量的缩进多行续写：折叠为空格
    const continuations: string[] = [];
    while (index < end) {
      const next = lines[index];
      if (next.trim() === "") {
        index += 1;
        continue;
      }
      const nextLead = next.length - next.trimStart().length;
      if (nextLead === 0) break;
      continuations.push(next.trim());
      index += 1;
    }
    if (continuations.length) value = [value, ...continuations].join(" ");
    metadata[key] = value;
  }
  return { metadata, bodyStart: end + 1 };
}

export function parsePersonaFrontmatter(
  input: string,
  fileName: string,
): ImportedPersonaDraft {
  const text = stripBom(input);
  const byteLength = new TextEncoder().encode(text).length;
  if (byteLength > MAX_IMPORT_BYTES) {
    throw new PersonaImportError(
      `文件过大：${byteLength} 字节，最多允许 ${MAX_IMPORT_BYTES} 字节。`,
    );
  }
  const lines = text.replace(/\r\n?/g, "\n").split("\n");
  let metadata: Record<string, string> = {};
  let body: string;
  if (lines[0]?.trim() === "---") {
    const parsed = parseFrontmatter(lines);
    metadata = parsed.metadata;
    body = lines.slice(parsed.bodyStart).join("\n").trim();
  } else {
    body = text.trim();
  }

  const fallbackName = fileName.replace(/\.(md|markdown|txt)$/i, "").trim();
  const rawName = "name" in metadata ? metadata.name.trim() : fallbackName;
  if (!rawName) {
    throw new PersonaImportError("名字不能为空：请在 frontmatter 填写 name 或使用有效文件名。");
  }
  if (!PERSONA_NAME_RE.test(rawName)) {
    throw new PersonaImportError(`名字只能使用字母、数字、_ 和 -（当前：${rawName}）。`);
  }
  const description = ("description" in metadata ? metadata.description : "").trim();
  if (charCount(description) > MAX_DESCRIPTION_CHARS) {
    throw new PersonaImportError(
      `描述不能超过 ${MAX_DESCRIPTION_CHARS} 字（当前 ${charCount(description)} 字）。`,
    );
  }
  if (charCount(body) > MAX_BODY_CHARS) {
    throw new PersonaImportError(
      `正文不能超过 ${MAX_BODY_CHARS} 字（当前 ${charCount(body)} 字）。`,
    );
  }
  return {
    name: rawName,
    description,
    body,
    default: parseBool(metadata.default),
  };
}

export async function readPersonaFile(file: File): Promise<ImportedPersonaDraft> {
  if (file.size > MAX_IMPORT_BYTES) {
    throw new PersonaImportError(
      `文件过大：${file.size} 字节，最多允许 ${MAX_IMPORT_BYTES} 字节。`,
    );
  }
  let text: string;
  try {
    if (typeof file.arrayBuffer === "function") {
      const buffer = await file.arrayBuffer();
      text = new TextDecoder("utf-8", { fatal: true }).decode(buffer);
    } else {
      text = await file.text();
    }
  } catch {
    throw new PersonaImportError("文件不是有效的 UTF-8 文本。");
  }
  return parsePersonaFrontmatter(text, file.name);
}
