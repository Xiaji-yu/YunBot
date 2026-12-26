import { expect, test } from "@playwright/test";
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

test.beforeEach(async ({ page }) => {
  await page.route("**/agent-web/api/overview", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(overviewFixture),
    });
  });
  await page.route("**/agent-web/api/settings", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(settings),
    });
  });
  await page.route("**/agent-web/api/personas/detail/*", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(personaDetailFixture()),
    });
  });
  await page.route("**/agent-web/api/personas", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(personaListFixture()),
    });
  });
  await page.route("**/agent-web/api/cron", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(cronListFixture),
    });
  });
  await page.route("**/agent-web/api/nudge", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(nudgeStateFixture),
    });
  });
  await page.route("**/agent-web/api/memory/nebula/item?*", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ content: "fixture memory", source: "e2e" }),
    });
  });
  await page.route("**/agent-web/api/memory/nebula?*", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(createNebulaFixture()),
    });
  });
  await page.route("**/agent-web/api/group-stats", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(groupStatsFixture),
    });
  });
  await page.route("**/agent-web/api/backup", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(createBackupFixture()),
    });
  });
  await page.route("**/agent-web/api/logs/files", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        files: [{ name: "agent.log", size: 42, mtime: 1_767_312_000, current: true }],
        errors: [],
      }),
    });
  });
  await page.route("**/agent-web/api/logs?*", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        file: "agent.log",
        lines: [{ ts: "2026-12-26T00:00:00Z", level: "INFO", logger: "yunbot", msg: "beta ready" }],
        errors: [],
        size: 42,
        start_offset: 0,
        end_offset: 42,
        returned: 1,
        reset: false,
        truncated: false,
      }),
    });
  });
});

test("login flow stores a session and opens the beta shell", async ({ page }) => {
  await page.route("**/agent-web/api/login", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ session: "e2e-session", expires_in: 7200 }),
    });
  });
  await page.goto(`${BASE}/login`);
  await page.getByLabel("访问 token").fill("e2e-token");
  await page.getByRole("button", { name: "登录控制台" }).click();
  await expect(page).toHaveURL(new RegExp(`${BASE}/overview$`));
  await expect(page.getByRole("heading", { name: "运行总览" })).toBeVisible();
  const storage = await page.evaluate(() => sessionStorage.getItem("agent_web_token"));
  expect(storage).toBe("e2e-session");
});

test("token fragment prefills the login form and is removed from history", async ({ page }) => {
  const fragmentValue = ["one", "time", "token"].join("-");
  await page.goto(`${BASE}/login#token=${fragmentValue}`);
  await expect(page.getByLabel("访问 token")).toHaveValue(fragmentValue);
  await expect(page).toHaveURL(new RegExp(`${BASE}/login$`));
  const storedValues = await page.evaluate(() =>
    Object.keys(sessionStorage).map((key) => sessionStorage.getItem(key)),
  );
  expect(storedValues).not.toContain(fragmentValue);
});

for (const width of [360, 390]) {
  test(`shell has no horizontal page overflow at ${width}px`, async ({ page }) => {
    await page.addInitScript(() => sessionStorage.setItem("agent_web_token", "e2e-session"));
    await page.setViewportSize({ width, height: 844 });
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
    const box = await dialog.boundingBox();
    expect(box).not.toBeNull();
    expect(Math.round((box?.x ?? 0) + (box?.width ?? 0))).toBeGreaterThanOrEqual(width - 1);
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

const p3Pages = [
  { path: "/settings/speech", heading: "语音", content: "运行状态" },
  { path: "/settings/mcp", heading: "MCP", content: "Blog" },
  { path: "/settings/persona", heading: "人格", content: "assistant" },
  { path: "/automation/cron", heading: "定时任务", content: "每日简报" },
  { path: "/automation/nudge", heading: "主动联系", content: "private:10001" },
  { path: "/data/memory", heading: "记忆星云", content: "项目事实" },
  { path: "/data/groups", heading: "群统计", content: "上周" },
  { path: "/data/backup", heading: "备份与恢复", content: "backup-2026-12-26T00-00-00Z.tar.gz" },
  { path: "/system/logs", heading: "日志", content: "beta ready" },
];

for (const item of p3Pages) {
  test(`${item.heading} renders its API data without mobile overflow`, async ({ page }) => {
    await page.addInitScript(() => sessionStorage.setItem("agent_web_token", "e2e-session"));
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(`${BASE}${item.path}`);

    await expect(page.getByRole("heading", { name: item.heading, exact: true })).toBeVisible();
    if (item.path === "/data/memory") {
      await expect(page.getByRole("option", { name: item.content, exact: true })).toBeAttached();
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
