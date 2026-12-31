import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ThemeToggle } from "../components/ThemeToggle";
import tokensCss from "../styles/tokens.css?raw";
import { THEME_STORAGE_KEY, initTheme, setTheme } from "./theme";

function resetTheme() {
  window.localStorage.clear();
  initTheme();
}

beforeEach(() => {
  vi.restoreAllMocks();
  resetTheme();
});

describe("界面主题", () => {
  it("默认使用工程图纸 主题，并在没有存储时保持暖纸工程风", () => {
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBeNull();
    expect(initTheme()).toBe("blueprint");
    expect(document.documentElement.dataset.theme).toBe("blueprint");
  });

  it("重载后恢复上次保存的经典墨绿备案主题", () => {
    window.localStorage.setItem(THEME_STORAGE_KEY, "classic");
    expect(initTheme()).toBe("classic");
    expect(document.documentElement.dataset.theme).toBe("classic");
  });

  it("忽略无效主题值并回退到默认工程图纸", () => {
    window.localStorage.setItem(THEME_STORAGE_KEY, "sepia");
    expect(initTheme()).toBe("blueprint");
    expect(document.documentElement.dataset.theme).toBe("blueprint");
  });

  it("存储不可用时仍允许本次会话切换主题", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("storage blocked");
    });
    expect(initTheme()).toBe("blueprint");
    vi.restoreAllMocks();

    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("storage blocked");
    });
    expect(() => setTheme("classic")).not.toThrow();
    expect(document.documentElement.dataset.theme).toBe("classic");
  });

  it("切换按钮同步 aria-pressed 并写入本地存储", async () => {
    const user = userEvent.setup();
    render(<ThemeToggle />);
    const group = screen.getByRole("group", { name: "界面主题" });
    const blueprint = within(group).getByRole("button", { name: "工程图纸" });
    const classic = within(group).getByRole("button", { name: "经典墨绿" });

    expect(blueprint).toHaveAttribute("aria-pressed", "true");
    expect(classic).toHaveAttribute("aria-pressed", "false");

    await user.click(classic);
    expect(document.documentElement.dataset.theme).toBe("classic");
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("classic");
    expect(classic).toHaveAttribute("aria-pressed", "true");
    expect(blueprint).toHaveAttribute("aria-pressed", "false");

    await user.click(blueprint);
    expect(document.documentElement.dataset.theme).toBe("blueprint");
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("blueprint");
    expect(blueprint).toHaveAttribute("aria-pressed", "true");
  });

  it("keeps classic on the shared layout dimensions while allowing palette and rounded skin tokens", () => {
    const classicBlock = tokensCss.match(
      /html\[data-theme="classic"\]\s*\{([\s\S]*?)\n\}/,
    )?.[1];
    expect(classicBlock).toBeDefined();
    expect(classicBlock).toContain("--accent: #08745c");
    expect(classicBlock).toContain("--paper: #f5f7f6");
    expect(classicBlock).toContain("--radius-sm: 7px");
    expect(classicBlock).toContain("--radius-md: 12px");
    expect(classicBlock).not.toMatch(
      /--(?:sidebar-width|topbar-height|bottom-nav-height|content-max|ease|motion-)/,
    );
    expect(classicBlock).not.toContain("屏显臻宋");
    expect(classicBlock).toMatch(/--font-mono:\s*"JetBrains Mono"/);
  });

  it("embeds the project PingXian font for the blueprint theme with system fallbacks", () => {
    const face = tokensCss.match(/@font-face\s*\{([^}]*)\}/)?.[1];
    expect(face).toBeDefined();
    expect(face).toMatch(/font-family:\s*"屏显臻宋"/);
    expect(face).toContain('url("../assets/fonts/pingxian-song.woff2")');
    expect(face).toContain('format("woff2")');
    expect(tokensCss).toMatch(/--font-sans:\s*"屏显臻宋",\s*-apple-system/);
    expect(tokensCss).toMatch(/--font-mono:\s*"屏显臻宋",\s*ui-monospace/);
    const classicBlock = tokensCss.match(
      /html\[data-theme="classic"\]\s*\{([\s\S]*?)\n\}/,
    )?.[1];
    expect(classicBlock).toBeDefined();
    const classicFonts = classicBlock!.match(/--font-(?:sans|mono):[^;]*/g) ?? [];
    expect(classicFonts.length).toBeGreaterThan(0);
    for (const declaration of classicFonts) {
      expect(declaration).not.toContain("屏显臻宋");
    }
  });

  it("响应其他标签页的 storage 主题变更", () => {
    window.dispatchEvent(
      new StorageEvent("storage", { key: THEME_STORAGE_KEY, newValue: "classic" }),
    );
    expect(document.documentElement.dataset.theme).toBe("classic");

    window.dispatchEvent(
      new StorageEvent("storage", { key: THEME_STORAGE_KEY, newValue: "blueprint" }),
    );
    expect(document.documentElement.dataset.theme).toBe("blueprint");
  });
});
