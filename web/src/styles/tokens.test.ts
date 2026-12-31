import tokensCss from "./tokens.css?raw";
import { describe, expect, it } from "vitest";

describe("间距刻度", () => {
  it("在 :root 提供六个共用间距 token 且经典墨绿不覆盖", () => {
    const root = tokensCss.match(/:root,\s*html\[data-theme="blueprint"\]\s*\{([\s\S]*?)\n\}/)?.[1];
    expect(root).toBeDefined();
    for (const [name, value] of [
      ["--space-1", "4px"], ["--space-2", "8px"], ["--space-3", "12px"],
      ["--space-4", "16px"], ["--space-5", "24px"], ["--space-6", "32px"],
    ]) {
      expect(root).toContain(`${name}: ${value}`);
    }
    const classic = tokensCss.match(/html\[data-theme="classic"\]\s*\{([\s\S]*?)\n\}/)?.[1];
    expect(classic).not.toMatch(/--space-\d/);
  });
});
