import { describe, expect, it } from "vitest";
import {
  MAX_IMPORT_BYTES,
  PersonaImportError,
  parsePersonaFrontmatter,
  readPersonaFile,
} from "./frontmatter";

describe("persona frontmatter import", () => {
  it("parses a normal markdown persona file", () => {
    const draft = parsePersonaFrontmatter(
      [
        "---",
        "name: writer",
        "description: 写作助手",
        "default: true",
        "---",
        "",
        "你是一位严谨的编辑。",
      ].join("\n"),
      "ignored.md",
    );
    expect(draft).toEqual({
      name: "writer",
      description: "写作助手",
      body: "你是一位严谨的编辑。",
      default: true,
    });
  });

  it("falls back to filename and full body without frontmatter", () => {
    const draft = parsePersonaFrontmatter("只有正文\n第二行", "legacy-name.txt");
    expect(draft.name).toBe("legacy-name");
    expect(draft.description).toBe("");
    expect(draft.body).toBe("只有正文\n第二行");
  });

  it("handles double-quoted escapes and single-quoted apostrophes", () => {
    const draft = parsePersonaFrontmatter(
      [
        "---",
        'name: "quoted"',
        'description: "你好 \\"世界\\"\\n第二行 \\u4f60\\u597d"',
        "---",
        "正文",
      ].join("\n"),
      "x.md",
    );
    expect(draft.name).toBe("quoted");
    expect(draft.description).toBe('你好 "世界"\n第二行 你好');

    const single = parsePersonaFrontmatter(
      ["---", "name: writer", "description: 'it''s fine'", "---", "b"].join("\n"),
      "x.md",
    );
    expect(single.description).toBe("it's fine");
  });

  it("parses block scalars (| strip and > fold) and multiline continuations", () => {
    const literal = parsePersonaFrontmatter(
      [
        "---",
        "name: writer",
        "description: |-",
        "  line one",
        "  line two",
        "---",
        "body",
      ].join("\n"),
      "x.md",
    );
    expect(literal.description).toBe("line one\nline two");

    const folded = parsePersonaFrontmatter(
      [
        "---",
        "name: writer",
        "description: >-",
        "  line one",
        "  line two",
        "---",
        "body",
      ].join("\n"),
      "x.md",
    );
    expect(folded.description).toBe("line one line two");

    const continuation = parsePersonaFrontmatter(
      ["---", "name: writer", "description: line one", "  line two", "---", "b"].join(
        "\n",
      ),
      "x.md",
    );
    expect(continuation.description).toBe("line one line two");

    const withUnknown = parsePersonaFrontmatter(
      [
        "---",
        "name: writer",
        "tags: [a, b]",
        "meta:",
        "  nested: value",
        "description: ok",
        "---",
        "b",
      ].join("\n"),
      "x.md",
    );
    expect(withUnknown.name).toBe("writer");
    expect(withUnknown.description).toBe("ok");
  });

  it("reports clear errors for malformed frontmatter and invalid names", () => {
    expect(() =>
      parsePersonaFrontmatter("---\nname: writer\nbody", "x.md"),
    ).toThrow(/缺少结束/);
    expect(() => parsePersonaFrontmatter("---\nname: bad name\n---\nbody", "x.md")).toThrow(
      PersonaImportError,
    );
    expect(() => parsePersonaFrontmatter("---\nname: ok\n---\nbody", "ok.md")).not.toThrow();
    expect(() =>
      parsePersonaFrontmatter("---\nname: ok\n---\n" + "x".repeat(20_001), "ok.md"),
    ).toThrow(/正文不能超过/);
    expect(() =>
      parsePersonaFrontmatter("x".repeat(MAX_IMPORT_BYTES + 1), "ok.md"),
    ).toThrow(/文件过大/);
  });

  it("reads a File and rejects non-UTF-8 / oversized files", async () => {
    const good = new File(
      ["---\nname: uploader\ndescription: 导入\n---\n正文"],
      "whatever.md",
      { type: "text/markdown" },
    );
    await expect(readPersonaFile(good)).resolves.toMatchObject({
      name: "uploader",
      description: "导入",
      body: "正文",
    });
    const bad = new File([new Uint8Array([0xff, 0xfe, 0x00])], "bad.md");
    await expect(readPersonaFile(bad)).rejects.toThrow(/UTF-8/);
  });
});
