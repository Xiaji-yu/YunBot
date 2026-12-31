import { expect, test, devices, type Page, type Route } from "@playwright/test";
import { cronListFixture } from "../src/features/automation/cron/fixtures";
import { nudgeStateFixture } from "../src/features/automation/nudge/fixtures";
import { createBackupFixture } from "../src/features/backup/fixtures";
import { groupStatsFixture } from "../src/features/groups/fixtures";
import { createNebulaFixture } from "../src/features/memory/fixtures";
import { mcpSettingsFixture } from "../src/features/mcp/fixtures";
import { overviewFixture } from "../src/features/overview/fixtures";
import { personaDetailFixture, personaListFixture } from "../src/features/persona/fixtures";
import { speechSettingsFixture } from "../src/features/speech/fixtures";
import { settingsFixture } from "../src/test/fixtures";

const BASE = "/agent-beta";
const speech = speechSettingsFixture();
const settings = mcpSettingsFixture({
  clusters: [...(settingsFixture.clusters ?? []), ...(speech.clusters ?? [])],
  tts: speech.tts,
});

function methodNotAllowed(route: Route) {
  return route.fulfill({
    status: 405,
    contentType: "application/json",
    body: JSON.stringify({ detail: "method_not_allowed" }),
  });
}

async function mockGetJson(page: Page, pattern: string | RegExp, payload: unknown) {
  await page.route(pattern, async (route) => {
    if (route.request().method() !== "GET") return methodNotAllowed(route);
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(payload),
    });
  });
}

type StructuralSnapshot = {
  keys: string[];
  styles: Array<Record<string, string>>;
  containerWidths: Record<string, number>;
  scrollWidth: number;
  clientWidth: number;
  visibleCad: number;
};

const STRUCTURAL_PROPERTIES = [
  "display",
  "position",
  "box-sizing",
  "padding-top",
  "padding-right",
  "padding-bottom",
  "padding-left",
  "border-top-width",
  "border-right-width",
  "border-bottom-width",
  "border-left-width",
  "row-gap",
  "column-gap",
  "flex-direction",
  "align-items",
  "justify-content",
  "text-align",
  "white-space",
  "visibility",
];

const CONTAINER_SELECTORS = [
  "header",
  "aside",
  "#main-content",
  '[data-testid="overview-page"]',
  '[data-testid="overview-page"] > section',
];

/**
 * 结构快照：只比较与字体无关的结构样式（盒模型、间距、栅格轨道数等），
 * 不比较随字体变化的文字度量与元素坐标。在页面上下文内执行，不得引用外部标识符。
 */
function collectStructure({
  properties,
  containers,
}: {
  properties: string[];
  containers: string[];
}): StructuralSnapshot {
  const trackCount = (value: string) =>
    value.trim().split(/\s+/).filter(Boolean).length;
  const keys: string[] = [];
  const styles: Array<Record<string, string>> = [];
  const elements = Array.from(document.body.querySelectorAll<HTMLElement>("*"));
  elements.forEach((element, index) => {
    if (element.closest("[data-cad]")) return;
    const style = getComputedStyle(element);
    if (style.display === "none" || style.visibility === "hidden") return;
    const rect = element.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;
    keys.push(`${index}:${element.tagName}`);
    const record: Record<string, string> = {};
    for (const property of properties) {
      record[property] = style.getPropertyValue(property);
    }
    record["grid-template-columns"] = String(
      trackCount(style.getPropertyValue("grid-template-columns")),
    );
    record["grid-template-rows"] = String(
      trackCount(style.getPropertyValue("grid-template-rows")),
    );
    styles.push(record);
  });

  const containerWidths: Record<string, number> = {};
  for (const selector of containers) {
    const element = document.querySelector<HTMLElement>(selector);
    if (!element) continue;
    const style = getComputedStyle(element);
    if (style.display === "none" || style.visibility === "hidden") continue;
    containerWidths[selector] = Number(
      element.getBoundingClientRect().width.toFixed(2),
    );
  }

  const visibleCad = Array.from(
    document.querySelectorAll<HTMLElement>("[data-cad]"),
  ).filter((element) => {
    const style = getComputedStyle(element);
    const rect = element.getBoundingClientRect();
    return (
      style.display !== "none" &&
      style.visibility !== "hidden" &&
      rect.width > 0 &&
      rect.height > 0
    );
  }).length;

  return {
    keys,
    styles,
    containerWidths,
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
    visibleCad,
  };
}

async function readStructuralSnapshot(page: Page): Promise<StructuralSnapshot> {
  await page.evaluate(() => document.fonts.ready);
  return page.evaluate(collectStructure, {
    properties: [...STRUCTURAL_PROPERTIES],
    containers: [...CONTAINER_SELECTORS],
  });
}

async function expectThemeStructureParity(page: Page) {
  await page.mouse.move(0, 0);
  const before = await readStructuralSnapshot(page);
  const current = await page.locator("html").getAttribute("data-theme");
  expect(["blueprint", "classic"]).toContain(current);
  if (current !== "blueprint" && current !== "classic") {
    throw new Error(`Unexpected theme: ${current}`);
  }
  const next = current === "blueprint" ? "classic" : "blueprint";
  const nextLabel = next === "classic" ? "经典墨绿" : "工程图纸";
  const currentLabel = current === "blueprint" ? "工程图纸" : "经典墨绿";

  await page
    .getByRole("button", { name: nextLabel, exact: true })
    .evaluate((element) => (element as HTMLElement).click());
  await expect(page.locator("html")).toHaveAttribute("data-theme", next);
  await page.mouse.move(0, 0);
  const after = await readStructuralSnapshot(page);

  if (next === "classic") {
    expect(after.visibleCad).toBe(0);
  }
  expect(before.scrollWidth).toBeLessThanOrEqual(before.clientWidth);
  expect(after.scrollWidth).toBeLessThanOrEqual(after.clientWidth);
  expect(after.clientWidth).toBe(before.clientWidth);
  expect(after.keys).toEqual(before.keys);
  before.styles.forEach((item, index) => {
    expect(after.styles[index], before.keys[index]).toEqual(item);
  });
  expect(after.containerWidths).toEqual(before.containerWidths);

  await page
    .getByRole("button", { name: currentLabel, exact: true })
    .evaluate((element) => (element as HTMLElement).click());
  await expect(page.locator("html")).toHaveAttribute("data-theme", current);
  await page.mouse.move(0, 0);
}

async function expectReducedMotionRevealToSettle(page: Page) {
  await expect(page.locator("[data-page-loading]")).toHaveCount(0);
  await page.evaluate(() => document.fonts.ready);
}

test.beforeEach(async ({ page }) => {
  await mockGetJson(page, "**/agent-web/api/overview", overviewFixture);
  await mockGetJson(page, "**/agent-web/api/settings", settings);
  await mockGetJson(page, "**/agent-web/api/personas/detail/*", personaDetailFixture());
  await mockGetJson(page, "**/agent-web/api/personas", personaListFixture());
  await mockGetJson(page, "**/agent-web/api/cron", cronListFixture);
  await mockGetJson(page, "**/agent-web/api/nudge", nudgeStateFixture);
  await page.route("**/agent-web/api/memory/nebula/item?*", async (route) => {
    if (route.request().method() !== "GET") return methodNotAllowed(route);
    const url = new URL(route.request().url());
    const kind = url.searchParams.get("kind") ?? "fact";
    const id = url.searchParams.get("id") ?? "101";
    const payload =
      kind === "kb"
        ? { kind, id: Number(id), chunk: "fixture knowledge chunk", source_id: "1", created_at: 0 }
        : kind === "session"
          ? {
              kind,
              id,
              scope: "private",
              messages: 2,
              summary: "fixture session summary",
              recent: [
                { role: "user", text: "fixture question", created_at: 1_764_000_000 },
                { role: "assistant", text: "fixture answer", created_at: 1_764_000_010 },
              ],
            }
          : kind === "user"
            ? {
                kind,
                id,
                persona: "fixture user persona",
                persona_growth: "stable",
                facts: 1,
                sessions: 2,
                messages: 4,
                chat_count: 2,
                user_label: "用户 #92994d68",
              }
            : {
                kind: "fact",
                id: Number(id),
                content: "fixture memory fact",
                source: "session:e2e",
                created_at: 1_764_000_000,
                user_label: "用户 #92994d68",
              };
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(payload),
    });
  });
  await mockGetJson(page, "**/agent-web/api/memory/nebula?*", createNebulaFixture());
  await mockGetJson(page, "**/agent-web/api/group-stats", groupStatsFixture);
  await mockGetJson(page, "**/agent-web/api/backup", createBackupFixture());
  await mockGetJson(page, "**/agent-web/api/logs/files", {
    generated_at: 1_767_312_000,
    files: [{ name: "agent.log", size: 42, mtime: 1_767_312_000, current: true }],
    errors: [],
  });
  await mockGetJson(page, "**/agent-web/api/logs?*", {
    file: "agent.log",
    lines: [
      { ts: "2026-12-26T00:00:00Z", level: "INFO", logger: "yunbot", msg: "beta ready" },
      { ts: "2026-12-26T00:00:01Z", level: "WARNING", logger: "yunbot.agent", msg: "fixture warning" },
    ],
    errors: [],
    generated_at: 1_767_312_000,
    size: 42,
    start_offset: 0,
    end_offset: 42,
    returned: 2,
    reset: false,
    truncated: false,
  });
});

test("login flow stores a session and opens the beta shell", async ({ page }) => {
  await page.route("**/agent-web/api/login", async (route) => {
    expect(route.request().method()).toBe("POST");
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ session: "e2e-session", expires_in: 7200 }),
    });
  });
  await page.goto(`${BASE}/login`);
  await page.getByLabel("访问密码").fill("e2e-token");
  await page.getByRole("button", { name: "登录控制台" }).click();
  await expect(page.getByRole("progressbar", { name: "登录验证进度" })).toBeVisible();
  await expect(page.getByText("正在验证秘钥").first()).toBeVisible();
  await expect(page).toHaveURL(new RegExp(`${BASE}/overview$`));
  await expect(page.getByRole("heading", { name: "运行总览" })).toBeVisible();
  const storage = await page.evaluate(() => sessionStorage.getItem("agent_web_token"));
  expect(storage).toBe("e2e-session");
});

test("login requires 2FA and retries with a TOTP code", async ({ page }) => {
  let attempts = 0;
  await page.route("**/agent-web/api/login", async (route) => {
    expect(route.request().method()).toBe("POST");
    attempts += 1;
    const body = route.request().postDataJSON() as { totp_code?: string };
    if (!body.totp_code) {
      await route.fulfill({
        status: 400,
        contentType: "application/json",
        body: JSON.stringify({ detail: "totp_required" }),
      });
      return;
    }
    if (body.totp_code !== "123456") {
      await route.fulfill({
        status: 401,
        contentType: "application/json",
        body: JSON.stringify({ detail: "totp_invalid" }),
      });
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ session: "e2e-totp-session", expires_in: 7200 }),
    });
  });

  await page.goto(`${BASE}/login`);
  await page.getByLabel("访问密码").fill("e2e-token");
  await page.getByRole("button", { name: "登录控制台" }).click();
  await expect(page.getByRole("alert")).toContainText("需要 2FA 验证码");
  await expect(page.getByLabel("访问密码")).toBeEnabled();
  await page.getByLabel("2FA 验证码").fill("123456");
  await page.getByRole("button", { name: "登录控制台" }).click();
  await expect(page).toHaveURL(new RegExp(`${BASE}/overview$`), { timeout: 10_000 });
  expect(attempts).toBe(2);
  expect(await page.evaluate(() => sessionStorage.getItem("agent_web_token"))).toBe(
    "e2e-totp-session",
  );
});

test("401 session expiry returns to login and restores the deep link after login", async ({ page }) => {
  await page.unroute("**/agent-web/api/memory/nebula?*");
  await page.route("**/agent-web/api/memory/nebula?*", async (route) => {
    if (route.request().method() !== "GET") return methodNotAllowed(route);
    const authorization = route.request().headers().authorization ?? "";
    if (authorization.includes("expired-session")) {
      await route.fulfill({
        status: 401,
        contentType: "application/json",
        body: JSON.stringify({ detail: "session_expired" }),
      });
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(createNebulaFixture()),
    });
  });
  await page.route("**/agent-web/api/login", async (route) => {
    expect(route.request().method()).toBe("POST");
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ session: "restored-session", expires_in: 7200 }),
    });
  });
  await page.addInitScript(() => sessionStorage.setItem("agent_web_token", "expired-session"));
  await page.goto(`${BASE}/data/memory?kind=fact`);
  await expect(page).toHaveURL(new RegExp(`${BASE}/login$`));
  expect(await page.evaluate(() => sessionStorage.getItem("agent_web_token"))).toBeNull();

  await page.getByLabel("访问密码").fill("e2e-token");
  await page.getByRole("button", { name: "登录控制台" }).click();
  await expect(page).toHaveURL(`${BASE}/data/memory?kind=fact`, { timeout: 10_000 });
  await expect(page.getByRole("heading", { name: "记忆星云" })).toBeVisible();
});

test("logout revokes the session and returns to login", async ({ page }) => {
  await page.route("**/agent-web/api/logout", async (route) => {
    expect(route.request().method()).toBe("POST");
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ ok: true }),
    });
  });
  await page.addInitScript(() => sessionStorage.setItem("agent_web_token", "e2e-session"));
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto(`${BASE}/overview`);
  await expect(page.getByRole("heading", { name: "运行总览" })).toBeVisible();
  await page.getByRole("button", { name: "退出登录" }).click();
  await expect(page).toHaveURL(new RegExp(`${BASE}/login$`));
  await expect(page.getByRole("heading", { name: "登录 YunBot 控制台" })).toBeVisible();
  expect(await page.evaluate(() => sessionStorage.getItem("agent_web_token"))).toBeNull();
  await expect(page.locator('[data-toast-viewport] [role="status"]')).toContainText("已退出登录");
});

test("token fragment prefills the login form and is removed from history", async ({ page }) => {
  const fragmentValue = ["one", "time", "token"].join("-");
  await page.goto(`${BASE}/login#token=${fragmentValue}`);
  await expect(page.getByLabel("访问密码")).toHaveValue(fragmentValue);
  await expect(page).toHaveURL(new RegExp(`${BASE}/login$`));
  const storedValues = await page.evaluate(() =>
    Object.keys(sessionStorage).map((key) => sessionStorage.getItem(key)),
  );
  expect(storedValues).not.toContain(fragmentValue);
});

test("settings writes through two-step confirmation and guards dirty edits", async ({ page }) => {
  const writes: Array<Record<string, unknown>> = [];
  await page.route("**/agent-web/api/settings/write", async (route) => {
    if (route.request().method() !== "POST") return methodNotAllowed(route);
    const body = route.request().postDataJSON() as Record<string, unknown>;
    writes.push(body);
    if (!body.confirm_token) {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          need_confirm: true,
          confirm_token: "e2e-setting-confirm-token",
          confirm_nonce: "e2e-setting-confirm-nonce",
          expires_in: 300,
          key: body.key,
          scope: "env",
          effective: "live",
          secret: false,
          clear: false,
          warning: "",
          old: "8",
          new: body.value,
        }),
      });
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        ok: true,
        key: body.key,
        scope: "env",
        old: "8",
        new: body.value,
        effective: "live",
        backup: "before.env",
        rev: "rev-agent-2",
      }),
    });
  });

  await page.addInitScript(() => sessionStorage.setItem("agent_web_token", "e2e-session"));
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto(`${BASE}/settings`);
  await page.getByRole("button", { name: /最大迭代次数/ }).click();
  const editor = page.getByRole("dialog", { name: "最大迭代次数" });
  await expect(editor).toBeVisible();
  const input = editor.getByLabel("新值");
  await input.fill("12");

  await editor.getByRole("button", { name: "关闭设置编辑器" }).click();
  const discard = page.getByRole("dialog", { name: "放弃未保存修改？" });
  await expect(discard).toBeVisible();
  await discard.getByRole("button", { name: "取消并关闭" }).click();
  await expect(discard).toHaveCount(0);
  await expect(editor.getByLabel("新值")).toHaveValue("12");

  await editor.getByRole("button", { name: "保存修改" }).click();
  const confirm = page.getByRole("dialog", { name: "确认写入配置" });
  await expect(confirm).toBeVisible();
  await confirm.getByRole("button", { name: "确认写入" }).click();
  await expect(page.locator('[data-toast-viewport] [role="status"]')).toContainText(
    "最大迭代次数 已保存并生效。",
  );
  await expect(editor).toHaveCount(0);
  expect(writes).toHaveLength(2);
  expect(writes[0]).toMatchObject({ key: "AGENT_MAX_ITERATIONS", value: "12", base_rev: "rev-agent-1" });
  expect(writes[1]).toMatchObject({
    key: "AGENT_MAX_ITERATIONS",
    value: "12",
    confirm_token: "e2e-setting-confirm-token",
    confirm_nonce: "e2e-setting-confirm-nonce",
  });
});

test("busy dialog keeps Escape and close controls disabled", async ({ page }) => {
  let releaseFirst!: () => void;
  let releaseSecond!: () => void;
  const firstGate = new Promise<void>((resolve) => {
    releaseFirst = resolve;
  });
  const secondGate = new Promise<void>((resolve) => {
    releaseSecond = resolve;
  });
  let calls = 0;
  await page.route("**/agent-web/api/settings/write", async (route) => {
    if (route.request().method() !== "POST") return methodNotAllowed(route);
    calls += 1;
    const body = route.request().postDataJSON() as Record<string, unknown>;
    if (!body.confirm_token) {
      await firstGate;
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          need_confirm: true,
          confirm_token: "e2e-busy-token",
          confirm_nonce: "e2e-busy-nonce",
          expires_in: 300,
          key: body.key,
          scope: "env",
          effective: "live",
          secret: false,
          clear: false,
          warning: "",
          old: "8",
          new: body.value,
        }),
      });
      return;
    }
    await secondGate;
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        ok: true,
        key: body.key,
        scope: "env",
        old: "8",
        new: body.value,
        effective: "live",
        backup: "before.env",
        rev: "rev-agent-2",
      }),
    });
  });

  await page.addInitScript(() => sessionStorage.setItem("agent_web_token", "e2e-session"));
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto(`${BASE}/settings`);
  await page.getByRole("button", { name: /最大迭代次数/ }).click();
  const editor = page.getByRole("dialog", { name: "最大迭代次数" });
  await editor.getByLabel("新值").fill("13");
  await editor.getByRole("button", { name: "保存修改" }).click();

  const closeEditor = editor.getByRole("button", { name: "关闭设置编辑器" });
  await expect(closeEditor).toBeDisabled();
  await page.keyboard.press("Escape");
  await expect(editor).toBeVisible();
  expect(calls).toBe(1);

  releaseFirst();
  const confirm = page.getByRole("dialog", { name: "确认写入配置" });
  await expect(confirm).toBeVisible();
  await confirm.getByRole("button", { name: "确认写入" }).click();
  await expect(confirm.getByRole("button", { name: "取消并关闭" })).toBeDisabled();
  await page.keyboard.press("Escape");
  await expect(confirm).toBeVisible();
  expect(calls).toBe(2);

  releaseSecond();
  await expect(confirm).toHaveCount(0);
  await expect(editor).toHaveCount(0);
});

test("provider save failure shows a clickable error toast outside the inert root", async ({ page }) => {
  await page.route("**/agent-web/api/settings/llm/providers", async (route) => {
    if (route.request().method() !== "POST") return methodNotAllowed(route);
    await route.fulfill({
      status: 500,
      contentType: "application/json",
      body: JSON.stringify({ detail: "provider_save_failed" }),
    });
  });
  await page.addInitScript(() => sessionStorage.setItem("agent_web_token", "e2e-session"));
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto(`${BASE}/settings/models`);
  await expect(page.getByRole("heading", { name: "模型与检索" })).toBeVisible();
  const card = page.locator("article").filter({ hasText: "主力供应商" });
  await card.getByRole("button", { name: "编辑" }).click();
  const editor = page.getByRole("dialog", { name: "编辑 LLM Provider" });
  await editor.getByLabel("名称").fill("主力供应商 E2E");
  await editor.getByRole("button", { name: "检查并保存" }).click();

  const toast = page.locator('[data-toast-viewport] [role="alert"]');
  await expect(toast).toContainText("provider_save_failed");
  expect(
    await toast.evaluate((element) => element.closest("#root") === null),
  ).toBe(true);
  await expect(page.getByRole("button", { name: "关闭提示" })).toBeVisible();
  await page.getByRole("button", { name: "关闭提示" }).click();
  await expect(toast).toHaveCount(0);
  await expect(editor).toBeVisible();
});

for (const width of [360, 390, 768]) {
  test(`shell has no horizontal page overflow at ${width}px`, async ({ page }) => {
    await page.addInitScript(() => sessionStorage.setItem("agent_web_token", "e2e-session"));
    await page.setViewportSize({ width, height: width >= 700 ? 1024 : 844 });
    await page.goto(`${BASE}/settings/models`);
    await expect(page.getByRole("heading", { name: "模型与检索" })).toBeVisible();
    await expect(page.getByRole("region", { name: "当前模型状态" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "主力供应商" })).toBeVisible();
    const sizes = await page.evaluate(() => ({
      scroll: document.documentElement.scrollWidth,
      client: document.documentElement.clientWidth,
    }));
    expect(sizes.scroll).toBeLessThanOrEqual(sizes.client);
    await page.getByRole("button", { name: "打开导航" }).click();
    const dialog = page.getByRole("dialog", { name: "导航" });
    await expect(dialog).toBeVisible();
    await expect(dialog.getByRole("link", { name: "模型与检索" })).toBeVisible();
    await expect(dialog).toHaveCSS("transform", "none");
    const box = await dialog.boundingBox();
    expect(box).not.toBeNull();
    expect(box!.x).toBeLessThanOrEqual(1);
    if (width <= 600) {
      expect(Math.abs(box!.width - width)).toBeLessThanOrEqual(1);
      await expect(dialog).toHaveCSS("border-left-width", "0px");
    } else {
      expect(box!.width).toBeLessThan(width);
    }
  });
}

test("setting group re-expands for its active cluster after history navigation", async ({ page }) => {
  await page.addInitScript(() => sessionStorage.setItem("agent_web_token", "e2e-session"));
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`${BASE}/settings?cluster=agent`);
  const navigation = page.getByRole("navigation", { name: "主导航" });
  const otherGroup = navigation.getByRole("button", { name: "其他" });
  await expect(otherGroup).toHaveAttribute("aria-expanded", "true");
  await otherGroup.click();
  await expect(otherGroup).toHaveAttribute("aria-expanded", "false");
  await navigation.getByRole("button", { name: "记忆与知识" }).click();
  await navigation.locator('a[href$="/settings?cluster=memory"]').click();
  await expect(page).toHaveURL(new RegExp(`${BASE}/settings\\?cluster=memory$`));
  await expect(navigation.getByRole("button", { name: "记忆与知识" })).toHaveAttribute(
    "aria-expanded",
    "true",
  );
  await expect(navigation.locator('a[href$="/settings?cluster=memory"]')).toHaveAttribute(
    "aria-current",
    "page",
  );
  await page.goBack();
  await expect(page).toHaveURL(new RegExp(`${BASE}/settings\\?cluster=agent$`));
  await expect(otherGroup).toHaveAttribute("aria-expanded", "true");
  await expect(navigation.locator('a[href$="/settings?cluster=agent"]')).toBeVisible();
});

test("settings restores its query and keeps search focus on mobile", async ({ page }) => {
  await page.addInitScript(() => sessionStorage.setItem("agent_web_token", "e2e-session"));
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`${BASE}/settings?q=history`);

  const search = page.getByRole("searchbox", { name: "搜索配置" });
  await expect(search).toHaveValue("history");
  await expect(page.getByText(/1 项匹配/)).toBeVisible();
  await search.focus();
  await page.waitForTimeout(10_000);
  await expect(search).toBeFocused();
  await expect(search).toHaveValue("history");

  const sizes = await page.evaluate(() => ({
    scroll: document.documentElement.scrollWidth,
    client: document.documentElement.clientWidth,
  }));
  expect(sizes.scroll).toBeLessThanOrEqual(sizes.client);

  await page.getByRole("button", { name: /历史 Token 预算/ }).click();
  const editor = page.getByRole("dialog", { name: "历史 Token 预算" });
  await expect(editor).toBeVisible();
  await expect(editor.getByText("来源", { exact: true })).toBeVisible();
  await editor.evaluate((el) =>
    Promise.all(el.getAnimations().map((animation) => animation.finished)),
  );
  const box = await editor.boundingBox();
  expect(box).not.toBeNull();
  expect(box!.x).toBeLessThanOrEqual(1);
  expect(Math.abs(box!.width - 390)).toBeLessThanOrEqual(1);
  await expect(editor).toHaveCSS("border-left-width", "0px");
});

test("overview keeps routing details accessible from the compact summary", async ({ page }) => {
  await page.addInitScript(() => sessionStorage.setItem("agent_web_token", "e2e-session"));
  await page.goto(`${BASE}/overview`);
  const model = page.getByRole("article", { name: "LLM 主备与线路" });
  await expect(model.getByText("当前生效模型")).toBeVisible();
  await expect(model.getByText("调用链")).toBeHidden();
  await model.getByText("线路详情").click();
  await expect(model.getByText("调用链")).toBeVisible();
});

test("overview switches the local trend range without refetching", async ({ page }) => {
  let overviewRequests = 0;
  page.on("request", (request) => {
    if (request.url().includes("/agent-web/api/overview")) overviewRequests += 1;
  });
  await page.addInitScript(() => sessionStorage.setItem("agent_web_token", "e2e-session"));
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`${BASE}/overview`);

  await expect(page.getByRole("heading", { name: "运行总览" })).toBeVisible();
  const initialRequests = overviewRequests;
  const range = page.getByRole("group", { name: "趋势范围" });
  await range.getByRole("button", { name: "15 天" }).click();
  await expect(range.getByRole("button", { name: "15 天" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  expect(overviewRequests).toBe(initialRequests);

  const sizes = await page.evaluate(() => ({
    scroll: document.documentElement.scrollWidth,
    client: document.documentElement.clientWidth,
  }));
  expect(sizes.scroll).toBeLessThanOrEqual(sizes.client);
});

test.use({ launchOptions: { ignoreDefaultArgs: ["--hide-scrollbars"] } });

test.describe("scrollbar layout", () => {
  for (const width of [1280, 390, 320]) {
    test(`scrollbar keeps shell edges stable at ${width}px`, async ({ page }) => {
      await page.addInitScript(() => sessionStorage.setItem("agent_web_token", "e2e-session"));
      await page.emulateMedia({ reducedMotion: "reduce" });
      await page.setViewportSize({ width, height: 800 });
      await page.goto(`${BASE}/overview`);
      await expect(page.getByRole("heading", { name: "运行总览" })).toBeVisible();
      await page.evaluate(() => document.fonts.ready);

      const shell = page.locator("header:has(+ #main-content), #main-content, nav[aria-label='移动端主导航']");
      const edges = () => shell.evaluateAll(
        (nodes) => nodes.map((node) => {
          const { left, right } = node.getBoundingClientRect();
          return [left, right];
        }),
      );
      for (const theme of ["blueprint", "classic"]) {
        await page.evaluate((value) => { document.documentElement.dataset.theme = value; }, theme);
        const short = await page.addStyleTag({ content: "#main-content > * { display: none !important }" });
        expect(await page.evaluate(() => document.documentElement.scrollHeight)).toBeLessThanOrEqual(800);
        const before = await edges();
        await short.evaluate((node) => node.parentNode?.removeChild(node));
        expect(await page.evaluate(() => document.documentElement.scrollHeight)).toBeGreaterThan(800);
        expect.soft(await edges(), theme).toEqual(before);
        const overflow = await page.evaluate(() => {
          const root = document.documentElement;
          return root.scrollWidth - root.clientWidth;
        });
        expect.soft(overflow).toBeLessThanOrEqual(0);
        if (width === 1280) {
          const nav = page.getByRole("navigation", { name: "主导航", exact: true });
          const compact = await page.addStyleTag({ content: "aside nav { height: 1px; overflow: hidden }" });
          const original = await nav.evaluate((node) => node.clientWidth);
          await compact.evaluate((node) => node.parentNode?.removeChild(node));
          const tall = await page.addStyleTag({ content: "aside nav { min-height: 200vh }" });
          expect.soft(await nav.evaluate((node) => node.clientWidth)).toBe(original);
          await tall.evaluate((node) => node.parentNode?.removeChild(node));
        } else {
          await page.getByRole("button", { name: "打开导航" }).click();
          await expect(page.getByRole("dialog", { name: "导航" })).toBeVisible();
          expect.soft(await edges(), theme).toEqual(before);
          await page.keyboard.press("Escape");
          await expect(page.getByRole("dialog")).toHaveCount(0);
          expect.soft(await edges(), theme).toEqual(before);
        }
      }
    });
  }
});

test("route changes update the document title and move focus to main", async ({ page }) => {
  await page.addInitScript(() => sessionStorage.setItem("agent_web_token", "e2e-session"));
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto(`${BASE}/overview`);
  await expect(page).toHaveTitle("工作台 · YunBot 控制台");
  await page.getByRole("link", { name: "日志" }).click();
  await expect(page).toHaveURL(new RegExp(`${BASE}/system/logs$`));
  await expect(page).toHaveTitle("日志 · YunBot 控制台");
  await expect(page.locator("#main-content")).toBeFocused();
});

test("config pages share the workbench stagger and replay on cluster switch", async ({ page }) => {
  await page.addInitScript(() => sessionStorage.setItem("agent_web_token", "e2e-session"));
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto(`${BASE}/overview`);
  await expect(page.getByRole("heading", { name: "运行总览" })).toBeVisible();

  const readReveal = () =>
    page.evaluate(() =>
      Array.from(document.querySelectorAll<HTMLElement>("#main-content .page-reveal-item")).map(
        (item) => ({
          tag: item.tagName,
          delay: item.style.getPropertyValue("--page-reveal-delay"),
          animation: getComputedStyle(item).animationName,
        }),
      ),
    );
  const expectStagger = async () => {
    await expect
      .poll(async () => (await readReveal()).length)
      .toBeGreaterThan(1);
    const items = await readReveal();
    expect(items[0].delay).toBe("0ms");
    expect(items[0].animation).toBe("page-reveal-rise");
    expect(new Set(items.map((item) => item.delay)).size).toBeGreaterThan(1);
  };

  for (const [menu, heading] of [
    ["模型与检索", "模型与检索"],
    ["语音", "语音"],
    ["MCP", "MCP"],
  ] as const) {
    await page.getByRole("link", { name: menu, exact: true }).click();
    await expect(page.getByRole("heading", { name: heading, exact: true })).toBeVisible();
    await expectStagger();
  }

  await page.goto(`${BASE}/settings?cluster=memory`);
  await expect(page.getByRole("heading", { name: "设置详情" })).toBeVisible();
  await expect(page.locator('[aria-label="当前功能簇"]')).toContainText("记忆");
  const navigation = page.getByRole("navigation", { name: "主导航" });
  await navigation.getByRole("button", { name: "其他" }).click();
  const clusterLink = navigation.getByRole("link", { name: "Agent 运行", exact: true });
  await expect(clusterLink).toBeVisible();
  await page.evaluate(() => {
    document
      .querySelectorAll("#main-content .page-reveal-item")
      .forEach((item) => item.classList.remove("page-reveal-item"));
  });
  await clusterLink.click();
  await expect(page.locator('[aria-label="当前功能簇"]')).toContainText("Agent 运行");
  await expectStagger();
});

test("config page reveal is not blocked by persistent warning alerts", async ({ page }) => {
  await page.addInitScript(() => sessionStorage.setItem("agent_web_token", "e2e-session"));
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.unroute("**/agent-web/api/settings");
  await mockGetJson(page, "**/agent-web/api/settings", { ...settings, write_enabled: false });
  await page.goto(`${BASE}/settings/models`);
  await expect(page.getByText("写面当前关闭", { exact: true })).toBeVisible();
  await expect
    .poll(() =>
      page.locator("#main-content .page-reveal-item").evaluateAll((items) =>
        items.map((item) => item.style.getPropertyValue("--page-reveal-delay")),
      ),
    )
    .toEqual(expect.arrayContaining(["0ms", "35ms", "70ms", "105ms"]));
});

const p3Pages = [
  { path: "/settings/speech", heading: "语音", content: "运行状态" },
  { path: "/settings/mcp", heading: "MCP", content: "Blog" },
  { path: "/settings/persona", heading: "人格", content: "assistant" },
  { path: "/automation/cron", heading: "定时任务", content: "每日简报" },
  { path: "/automation/nudge", heading: "主动联系", content: "private:10001" },
  { path: "/data/memory", heading: "记忆星云", content: "查看事实 101" },
  { path: "/data/groups", heading: "群统计", content: "上周" },
  { path: "/data/backup", heading: "备份与恢复", content: "yunbot-2026-12-26.sql.gz" },
  { path: "/system/logs", heading: "日志", content: "beta ready" },
];

for (const item of p3Pages) {
  test(`${item.heading} renders its API data without mobile overflow`, async ({ page }) => {
    await page.addInitScript(() => sessionStorage.setItem("agent_web_token", "e2e-session"));
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(`${BASE}${item.path}`);

    await expect(page.getByRole("heading", { name: item.heading, exact: true })).toBeVisible();
    if (item.path === "/data/memory") {
      await expect(page.getByRole("button", { name: item.content })).toBeVisible();
    } else {
      await expect(page.getByText(item.content, { exact: false }).first()).toBeVisible();
    }
    const sizes = await page.evaluate(() => ({
      scroll: document.documentElement.scrollWidth,
      client: document.documentElement.clientWidth,
    }));
    expect(sizes.scroll).toBeLessThanOrEqual(sizes.client);
  });
}

test("new console loads the bundled PingXian font for the blueprint theme without external requests", async ({ page }) => {
  const fontRequests: string[] = [];
  page.on("request", (request) => {
    if (request.resourceType() === "font") fontRequests.push(request.url());
  });
  await page.addInitScript(() => {
    localStorage.setItem("yunbot_ui_theme", "blueprint");
  });
  await page.goto(`${BASE}/login`);
  await expect(page.getByRole("heading", { name: "登录 YunBot 控制台" })).toBeVisible();

  const info = await page.evaluate(async () => {
    await document.fonts.ready;
    const rootStyle = getComputedStyle(document.documentElement);
    const probe = document.createElement("span");
    probe.className = "mono";
    probe.textContent = "font-probe";
    document.body.appendChild(probe);
    const monoFamily = getComputedStyle(probe).fontFamily;
    probe.remove();
    return {
      sansVar: rootStyle.getPropertyValue("--font-sans").trim(),
      monoVar: rootStyle.getPropertyValue("--font-mono").trim(),
      bodyFamily: getComputedStyle(document.body).fontFamily,
      monoFamily,
      faces: Array.from(document.fonts).map((face) => ({
        family: face.family.replace(/["']/g, ""),
        status: face.status,
      })),
      loaded: document.fonts.check('16px "屏显臻宋"'),
    };
  });

  expect(info.sansVar).toMatch(/^"?屏显臻宋"?/);
  expect(info.monoVar).toMatch(/^"?屏显臻宋"?/);
  expect(info.bodyFamily).toContain("屏显臻宋");
  expect(info.monoFamily).toContain("屏显臻宋");
  expect(info.loaded).toBe(true);
  expect(info.faces).toContainEqual({ family: "屏显臻宋", status: "loaded" });
  const pageOrigin = new URL(page.url()).origin;
  expect(
    fontRequests.filter(
      (url) => /^https?:/i.test(url) && new URL(url).origin !== pageOrigin,
    ),
  ).toEqual([]);

  await page.getByRole("button", { name: "经典墨绿", exact: true }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "classic");
  const classic = await page.evaluate(async () => {
    await document.fonts.ready;
    const probe = document.createElement("span");
    probe.className = "mono";
    probe.textContent = "font-probe";
    document.body.appendChild(probe);
    probe.getBoundingClientRect();
    await document.fonts.ready;
    probe.remove();
    return {
      bodyFamily: getComputedStyle(document.body).fontFamily,
      faces: Array.from(document.fonts).map((face) => ({
        family: face.family.replace(/["']/g, ""),
        status: face.status,
      })),
    };
  });
  expect(classic.bodyFamily).not.toContain("屏显臻宋");
  expect(classic.bodyFamily).not.toBe(info.bodyFamily);
  expect(classic.faces).toContainEqual({ family: "JetBrains Mono", status: "loaded" });
  expect(
    fontRequests.filter(
      (url) => /^https?:/i.test(url) && new URL(url).origin !== pageOrigin,
    ),
  ).toEqual([]);
});

for (const viewport of [
  { width: 1280, height: 900 },
  { width: 390, height: 844 },
]) {
  test(`initial-beta and classic themes keep identical login structure at ${viewport.width}px`, async ({ page }) => {
    await page.addInitScript(() => {
      localStorage.setItem("yunbot_ui_theme", "blueprint");
    });
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.setViewportSize(viewport);
    await page.goto(`${BASE}/login`);
    await expect(page.getByRole("heading", { name: "登录 YunBot 控制台" })).toBeVisible();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "blueprint");
    if (viewport.width >= 900) {
      await expect(page.getByText("420 × AUTO", { exact: true })).toBeVisible();
    }
    await expectThemeStructureParity(page);
  });
}

test("login verification loader keeps identical structure in both themes", async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem("yunbot_ui_theme", "blueprint");
  });
  // 登录响应挂起到两次结构快照都采集完为止：验证卡在比对期间不会因登录完成而卸载。
  let releaseLogin!: () => void;
  const loginGate = new Promise<void>((resolve) => {
    releaseLogin = resolve;
  });
  await page.route("**/agent-web/api/login", async (route) => {
    expect(route.request().method()).toBe("POST");
    await loginGate;
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ session: "e2e-session", expires_in: 7200 }),
    });
  });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto(`${BASE}/login`);
  await page.getByLabel("访问密码").fill("e2e-token");
  await page.getByRole("button", { name: "登录控制台" }).click();
  await expect(page.getByRole("progressbar", { name: "登录验证进度" })).toBeVisible();
  // 进度在登录请求挂起期间每 50ms 递增：等它离开 0% 再拍快照，
  // 否则 scaleX(0) 的 lineFill 宽度为 0 会被结构快照过滤，两次快照数量不一致。
  await expect(page.getByRole("progressbar", { name: "登录验证进度" })).not.toHaveAttribute(
    "aria-valuenow",
    "0",
  );

  const before = await readStructuralSnapshot(page);
  await page.evaluate(() => {
    document.documentElement.dataset.theme = "classic";
  });
  const after = await readStructuralSnapshot(page);
  await page.evaluate(() => {
    document.documentElement.dataset.theme = "blueprint";
  });
  releaseLogin();
  await page.waitForURL(new RegExp(`${BASE}/overview$`));

  expect(after.visibleCad).toBe(0);
  expect(before.scrollWidth).toBeLessThanOrEqual(before.clientWidth);
  expect(after.scrollWidth).toBeLessThanOrEqual(after.clientWidth);
  expect(after.clientWidth).toBe(before.clientWidth);
  expect(after.keys).toEqual(before.keys);
  before.styles.forEach((item, index) => {
    expect(after.styles[index], before.keys[index]).toEqual(item);
  });
  expect(after.containerWidths).toEqual(before.containerWidths);
});

test("initial-beta and classic themes keep identical shell and config page structure", async ({ page }) => {
  await page.addInitScript(() => {
    sessionStorage.setItem("agent_web_token", "e2e-session");
    localStorage.setItem("yunbot_ui_theme", "blueprint");
  });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.setViewportSize({ width: 1280, height: 900 });

  const pages = [
    { path: "/overview", heading: "运行总览" },
    { path: "/settings/models", heading: "模型与检索" },
    { path: "/settings/speech", heading: "语音" },
    { path: "/settings/mcp", heading: "MCP" },
    { path: "/change-password", heading: "修改访问密码" },
  ];
  for (const item of pages) {
    await page.goto(`${BASE}${item.path}`);
    await expect(page.getByRole("heading", { name: item.heading, exact: true })).toBeVisible();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "blueprint");
    if (item.path === "/change-password") {
      await expect(page.getByText("账户安全 · DWG 02", { exact: true })).toBeVisible();
    } else {
      await expect(page.getByText(/DWG \d+ · SCALE 1:1 · GRID 32/)).toBeVisible();
    }
    if (item.path === "/overview") {
      await expect(page.getByText("REV A", { exact: true })).toBeVisible();
    }
    await expectReducedMotionRevealToSettle(page);
    await expectThemeStructureParity(page);
  }

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`${BASE}/overview`);
  await expect(page.getByRole("heading", { name: "运行总览" })).toBeVisible();
  await page.getByRole("button", { name: "打开导航" }).click();
  await expect(page.getByRole("dialog", { name: "导航" })).toBeVisible();
  await expectReducedMotionRevealToSettle(page);
  await expectThemeStructureParity(page);
});

for (const size of [
  { width: 390, height: 844 },
  { width: 768, height: 1024 },
  { width: 1024, height: 768 },
  { width: 844, height: 390 },
]) {
  test(`login page adapts at ${size.width}x${size.height}`, async ({ page }) => {
    await page.setViewportSize(size);
    await page.goto(`${BASE}/login`);
    await expect(page.getByRole("heading", { name: "登录 YunBot 控制台" })).toBeVisible();
    await expect(page.getByRole("button", { name: "登录控制台" })).toBeVisible();
    const sizes = await page.evaluate(() => ({
      scroll: document.documentElement.scrollWidth,
      client: document.documentElement.clientWidth,
    }));
    expect(sizes.scroll).toBeLessThanOrEqual(sizes.client);
    if (size.height >= 390) {
      await expect(page.getByLabel("访问密码")).toBeInViewport();
    }
  });
}

for (const width of [1280, 1440]) {
  test(`desktop shell keeps grouped navigation visible at ${width}px`, async ({ page }) => {
    await page.addInitScript(() => sessionStorage.setItem("agent_web_token", "e2e-session"));
    await page.setViewportSize({ width, height: 900 });
    await page.goto(`${BASE}/overview`);
    const navigation = page.getByRole("navigation", { name: "主导航" });
    const category = navigation.getByRole("button", { name: "记忆与知识" });
    await expect(navigation.getByRole("link", { name: "模型与检索" })).toBeVisible();
    await expect(navigation.getByRole("link", { name: "全部设置" })).toHaveCount(0);
    await expect(category).toHaveAttribute("aria-expanded", "false");
    await category.click();
    await expect(category).toHaveAttribute("aria-expanded", "true");
    await expect(navigation.locator('a[href$="/settings?cluster=memory"]')).toBeVisible();
    await expect(navigation.locator('a[href$="/settings?cluster=llm"]')).toHaveCount(0);
    await expect(navigation.getByRole("link", { name: "日志" })).toBeVisible();
    const sizes = await page.evaluate(() => ({
      scroll: document.documentElement.scrollWidth,
      client: document.documentElement.clientWidth,
    }));
    expect(sizes.scroll).toBeLessThanOrEqual(sizes.client);
  });
}

test("tooltips bind descriptions to real triggers and stay inside the viewport", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto(`${BASE}/login`);
  const help = page.getByRole("button", { name: "2FA 帮助" });
  await help.focus();
  const tooltip = page.getByRole("tooltip");
  await expect(tooltip).toBeVisible();
  const describedBy = await help.getAttribute("aria-describedby");
  expect(describedBy).toBeTruthy();
  expect(await tooltip.getAttribute("id")).toBe(describedBy);
  const tooltipBox = await tooltip.boundingBox();
  expect(tooltipBox).not.toBeNull();
  expect(tooltipBox!.x).toBeGreaterThanOrEqual(0);
  expect(tooltipBox!.y).toBeGreaterThanOrEqual(0);
  expect(tooltipBox!.x + tooltipBox!.width).toBeLessThanOrEqual(1280);
  expect(tooltipBox!.y + tooltipBox!.height).toBeLessThanOrEqual(900);

  await page.addInitScript(() => sessionStorage.setItem("agent_web_token", "e2e-session"));
  await page.goto(`${BASE}/overview`);
  const badge = page.getByRole("button", { name: "新版 beta" });
  await badge.focus();
  const badgeTooltip = page.getByRole("tooltip");
  await expect(badgeTooltip).toBeVisible();
  const badgeDescribedBy = await badge.getAttribute("aria-describedby");
  expect(badgeDescribedBy).toBeTruthy();
  expect(await badgeTooltip.getAttribute("id")).toBe(badgeDescribedBy);
  const badgeBox = await badge.boundingBox();
  const badgeTooltipBox = await badgeTooltip.boundingBox();
  expect(badgeBox).not.toBeNull();
  expect(badgeTooltipBox).not.toBeNull();
  expect(badgeTooltipBox!.y).toBeGreaterThanOrEqual(badgeBox!.y + badgeBox!.height);
  expect(badgeTooltipBox!.y + badgeTooltipBox!.height).toBeLessThanOrEqual(900);
});

test("mobile bottom navigation does not cover the last action or touch targets", async ({ page }) => {
  await page.addInitScript(() => sessionStorage.setItem("agent_web_token", "e2e-session"));
  await page.setViewportSize({ width: 390, height: 844 });
  const nav = page.getByRole("navigation", { name: "移动端主导航" });
  const checkClearAndHit = async (locator: ReturnType<Page["locator"]>) => {
    await locator.scrollIntoViewIfNeeded();
    await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
    await expect(locator).toBeVisible();
    const box = await locator.boundingBox();
    const navBox = await nav.boundingBox();
    expect(box).not.toBeNull();
    expect(navBox).not.toBeNull();
    expect(box!.y + box!.height).toBeLessThanOrEqual(navBox!.y + 1);
    const hitsSelf = await locator.evaluate((element) => {
      const rect = element.getBoundingClientRect();
      const hit = document.elementFromPoint(
        rect.left + rect.width / 2,
        rect.top + rect.height / 2,
      );
      return hit === element || (hit !== null && element.contains(hit));
    });
    expect(hitsSelf).toBe(true);
  };
  const expectMinTouchLocator = async (
    elements: ReturnType<Page["locator"]>,
    minimum = 44,
  ) => {
    await expect(elements.first()).toBeVisible();
    const count = await elements.count();
    for (let index = 0; index < count; index += 1) {
      const element = elements.nth(index);
      if (!(await element.isVisible())) continue;
      const box = await element.boundingBox();
      expect(box).not.toBeNull();
      expect(box!.height).toBeGreaterThanOrEqual(minimum - 0.5);
      expect(box!.width).toBeGreaterThanOrEqual(minimum - 0.5);
    }
  };
  const expectMinTouch = (selector: string, minimum = 44) =>
    expectMinTouchLocator(page.locator(selector), minimum);

  await page.goto(`${BASE}/data/memory`);
  await expect(page.getByRole("heading", { name: "记忆星云" })).toBeVisible();
  await expectMinTouch('[role="group"][aria-label="按记忆类型筛选"] button');
  await expectMinTouch('input[type="search"], select');
  const loadMore = page.getByRole("button", { name: /加载更多/ });
  await checkClearAndHit(loadMore);
  await loadMore.click();

  await page.goto(`${BASE}/data/backup`);
  await expect(page.getByRole("heading", { name: "备份与恢复" })).toBeVisible();
  const restoreRisk = page.getByRole("button", { name: /查看恢复风险/ });
  await checkClearAndHit(restoreRisk);
  await restoreRisk.click();
  await expect(page.getByRole("dialog", { name: "恢复风险确认" })).toBeVisible();
  await page.getByRole("button", { name: "关闭恢复风险说明" }).click();

  await page.goto(`${BASE}/data/groups`);
  await expect(page.getByRole("heading", { name: "群统计" })).toBeVisible();
  await expectMinTouch('[role="group"][aria-labelledby="window-filter-label"] button');
  await expectMinTouch("#group-filter");

  await page.goto(`${BASE}/system/logs`);
  await expect(page.getByRole("heading", { name: "日志" })).toBeVisible();
  await expectMinTouch("#log-file, #log-level, #log-bytes, #log-module, #log-grep");
  await expectMinTouch('label[for="log-pin"]');

  await page.goto(`${BASE}/automation/cron`);
  await expect(page.getByRole("heading", { name: "定时任务" })).toBeVisible();
  const cronLast = page.locator("main").getByRole("button").last();
  await checkClearAndHit(cronLast);

  await page.goto(`${BASE}/settings/models`);
  await expect(page.getByRole("heading", { name: "模型与检索" })).toBeVisible();
  await expectMinTouch('nav[aria-label="相关配置明细"] a');
  await expectMinTouch("article button");
  const modelsLast = page.locator("main").getByRole("button").last();
  await checkClearAndHit(modelsLast);

  await page.goto(`${BASE}/settings`);
  await expect(page.getByRole("heading", { name: "设置详情" })).toBeVisible();
  await expectMinTouch('input[type="search"]');
  const settingsLast = page.locator("main").getByRole("button").last();
  await checkClearAndHit(settingsLast);

  await page.getByRole("button", { name: "打开导航" }).focus();
  await page.getByRole("button", { name: "打开导航" }).click();
  const drawer = page.getByRole("dialog", { name: "导航" });
  await expect(drawer).toBeVisible();
  await expectMinTouchLocator(drawer.locator("button, a"));
  await page.keyboard.press("Escape");
  await expect(drawer).toHaveCount(0);
  await expect(page.getByRole("button", { name: "打开导航" })).toBeFocused();
});

test.describe("mobile device", () => {
  test.use({
    viewport: { width: 390, height: 844 },
    userAgent: devices["Pixel 7"].userAgent,
    deviceScaleFactor: devices["Pixel 7"].deviceScaleFactor,
    isMobile: true,
    hasTouch: true,
  });

  test("drawer is full-screen, traps focus, and restores the opener", async ({ page }) => {
    await page.addInitScript(() => sessionStorage.setItem("agent_web_token", "e2e-session"));
    await page.goto(`${BASE}/overview`);
    const menu = page.getByRole("button", { name: "打开导航" });
    await menu.focus();
    await menu.click();
    const drawer = page.getByRole("dialog", { name: "导航" });
    await expect(drawer).toBeVisible();
    const box = await drawer.boundingBox();
    expect(box).not.toBeNull();
    expect(box!.x).toBeLessThanOrEqual(1);
    expect(Math.abs(box!.width - 390)).toBeLessThanOrEqual(1);
    await expect(drawer).toHaveCSS("border-left-width", "0px");
    for (let index = 0; index < 5; index += 1) {
      await page.keyboard.press("Tab");
      expect(await page.evaluate(() => {
        const active = document.activeElement;
        const dialog = document.querySelector('[role="dialog"]');
        return Boolean(active && dialog && dialog.contains(active));
      })).toBe(true);
    }
    await page.keyboard.press("Escape");
    await expect(drawer).toHaveCount(0);
    await expect(menu).toBeFocused();
  });
});
