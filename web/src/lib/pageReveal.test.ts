import { afterEach, describe, expect, it, vi } from "vitest";
import {
  PAGE_REVEAL_CLASS,
  PAGE_REVEAL_DELAY_VAR,
  PAGE_REVEAL_INDEX_VAR,
  PAGE_REVEAL_MAX_DELAY_MS,
  bindPageReveal,
  resetPageReveal,
  staggerReveal,
} from "./pageReveal";

function createRoot(markup: string): HTMLDivElement {
  const root = document.createElement("div");
  root.innerHTML = markup;
  document.body.appendChild(root);
  return root;
}

function stubReducedMotion(matches: boolean) {
  vi.stubGlobal(
    "matchMedia",
    vi.fn().mockReturnValue({ matches }),
  );
}

function baseClasses(items: HTMLElement[]): string[] {
  return items.map((item) =>
    Array.from(item.classList)
      .filter((name) => name !== PAGE_REVEAL_CLASS)
      .join(" "),
  );
}

afterEach(() => {
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
});

describe("staggerReveal", () => {
  it("assigns increasing DOM-order indices to major blocks without selecting nested or inline elements", () => {
    const root = createRoot(`
      <div class="page">
        <header><h1>标题</h1><span>BADGE</span></header>
        <section>
          <div class="lead">第一段</div>
          <div class="lead">第二段</div>
        </section>
        <ul>
          <li><span>条目一</span></li>
          <li><span>条目二</span></li>
        </ul>
        <p>纯文本段落</p>
        <button type="button">操作</button>
      </div>
    `);

    const items = staggerReveal(root);
    expect(items.map((item) => item.tagName)).toEqual([
      "HEADER",
      "DIV",
      "DIV",
      "UL",
    ]);
    expect(items.map((item) => item.style.getPropertyValue(PAGE_REVEAL_INDEX_VAR))).toEqual([
      "0",
      "1",
      "2",
      "3",
    ]);
    const delays = items.map((item) =>
      Number.parseInt(item.style.getPropertyValue(PAGE_REVEAL_DELAY_VAR), 10),
    );
    expect(delays).toEqual([0, 50, 100, 150]);
    expect(items.every((item) => item.classList.contains(PAGE_REVEAL_CLASS))).toBe(true);

    // 嵌套区块与 inline 元素不应被单独标记。
    expect(root.querySelector("li")?.classList.contains(PAGE_REVEAL_CLASS)).toBe(false);
    expect(root.querySelector("span")?.classList.contains(PAGE_REVEAL_CLASS)).toBe(false);
    expect(root.querySelector("button")?.classList.contains(PAGE_REVEAL_CLASS)).toBe(false);
    expect(root.querySelector("h1")?.classList.contains(PAGE_REVEAL_CLASS)).toBe(false);
    expect(root.querySelector("section")?.classList.contains(PAGE_REVEAL_CLASS)).toBe(false);
  });

  it("stops at card-like panels instead of marking their inner blocks", () => {
    const root = createRoot(`
      <div class="page">
        <div class="panel" style="border: 1px solid #111; background-color: #fff">
          <div class="panel-header">面板标题</div>
          <div class="panel-body">面板内容</div>
        </div>
        <div class="plain">
          <div class="cell">单元格一</div>
          <div class="cell">单元格二</div>
        </div>
      </div>
    `);

    const items = staggerReveal(root);
    // 带边框/背景的面板作为整体区块；普通排版 div 展开为两个子块。
    expect(baseClasses(items)).toEqual(["panel", "cell", "cell"]);
    expect(items.map((item) => item.style.getPropertyValue(PAGE_REVEAL_INDEX_VAR))).toEqual([
      "0",
      "1",
      "2",
    ]);
    expect(root.querySelector(".panel-header")?.classList.contains(PAGE_REVEAL_CLASS)).toBe(
      false,
    );
  });

  it("expands marked card containers into individually staggered leaf items", () => {
    const root = createRoot(`
      <div class="page" data-page-reveal-expand="">
        <section class="cluster" style="border: 1px solid #111; background-color: #fff" data-page-reveal-expand="">
          <header class="cluster-header">分组标题</header>
          <div class="items">
            <button type="button" class="item" data-page-reveal-leaf="">设置一</button>
            <button type="button" class="item" data-page-reveal-leaf="">设置二</button>
            <button type="button" class="item" data-page-reveal-leaf="">设置三</button>
          </div>
        </section>
      </div>
    `);

    const items = staggerReveal(root);
    expect(items.map((item) => item.tagName)).toEqual([
      "HEADER",
      "BUTTON",
      "BUTTON",
      "BUTTON",
    ]);
    expect(
      items.map((item) => item.style.getPropertyValue(PAGE_REVEAL_DELAY_VAR)),
    ).toEqual(["0ms", "50ms", "100ms", "150ms"]);
    expect(root.querySelector(".cluster")?.classList.contains(PAGE_REVEAL_CLASS)).toBe(false);
    expect(root.querySelector(".items")?.classList.contains(PAGE_REVEAL_CLASS)).toBe(false);
  });

  it("skips hidden, aria-hidden, fixed/sticky overlays and dialog/menu containers", () => {
    const root = createRoot(`
      <div class="page">
        <div class="visible-before">可见一</div>
        <div hidden>隐藏属性</div>
        <div style="display: none">display none</div>
        <div style="visibility: hidden">visibility hidden</div>
        <div aria-hidden="true">无障碍隐藏</div>
        <div style="position: fixed">固定浮层</div>
        <div style="position: sticky">粘性浮层</div>
        <div role="dialog">对话框</div>
        <div role="menu">下拉菜单</div>
        <div role="tooltip">提示气泡</div>
        <div class="overlay-parent" style="position: fixed">
          <div class="overlay-child">浮层内容</div>
        </div>
        <div class="visible-after">可见二</div>
      </div>
    `);

    const items = staggerReveal(root);
    expect(baseClasses(items)).toEqual(["visible-before", "visible-after"]);
    expect(items.map((item) => item.style.getPropertyValue(PAGE_REVEAL_INDEX_VAR))).toEqual([
      "0",
      "1",
    ]);
  });

  it("does not mark anything when prefers-reduced-motion is reduce", () => {
    stubReducedMotion(true);
    const root = createRoot(`
      <div class="page">
        <header><h1>标题</h1></header>
        <section><div>内容</div></section>
      </div>
    `);

    const items = staggerReveal(root);
    expect(items).toEqual([]);
    expect(root.querySelector(`.${PAGE_REVEAL_CLASS}`)).toBeNull();
    expect(root.innerHTML).not.toContain(PAGE_REVEAL_DELAY_VAR);
  });

  it("cleans previous marks and retriggers fresh indices on repeated calls", () => {
    const root = createRoot(`
      <div class="page">
        <div class="first">一</div>
        <div class="second">二</div>
        <div class="third">三</div>
      </div>
    `);

    const firstCall = staggerReveal(root);
    expect(baseClasses(firstCall)).toEqual(["first", "second", "third"]);

    // 让第一项隐藏后重新触发：旧标记应被清理，其余项索引应重新从 0 开始递增。
    root.querySelector<HTMLElement>(".first")!.hidden = true;
    const secondCall = staggerReveal(root);
    expect(baseClasses(secondCall)).toEqual(["second", "third"]);
    const first = root.querySelector<HTMLElement>(".first")!;
    expect(first.classList.contains(PAGE_REVEAL_CLASS)).toBe(false);
    expect(first.style.getPropertyValue(PAGE_REVEAL_INDEX_VAR)).toBe("");
    expect(secondCall.map((item) => item.style.getPropertyValue(PAGE_REVEAL_INDEX_VAR))).toEqual([
      "0",
      "1",
    ]);
    expect(secondCall.map((item) => item.style.getPropertyValue(PAGE_REVEAL_DELAY_VAR))).toEqual([
      "0ms",
      "50ms",
    ]);

    resetPageReveal(root);
    expect(root.querySelector(`.${PAGE_REVEAL_CLASS}`)).toBeNull();
  });

  it("caps the stagger delay so long pages still settle within about 0.8s", () => {
    const cells = Array.from({ length: 12 }, (_, index) => `<div class="cell">${index}</div>`).join("");
    const root = createRoot(`<div class="page"><div class="summary">摘要</div><div class="plain">${cells}</div></div>`);

    // plain 有 12 个子块，会被展开；验证索引仍递增但延迟封顶。
    const items = staggerReveal(root);
    const indices = items.map((item) =>
      Number(item.style.getPropertyValue(PAGE_REVEAL_INDEX_VAR)),
    );
    expect(indices).toEqual([0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]);
    const delays = items.map((item) =>
      Number.parseInt(item.style.getPropertyValue(PAGE_REVEAL_DELAY_VAR), 10),
    );
    expect(Math.max(...delays)).toBe(PAGE_REVEAL_MAX_DELAY_MS);
    expect(delays[8]).toBe(PAGE_REVEAL_MAX_DELAY_MS);
    expect(delays[11]).toBe(PAGE_REVEAL_MAX_DELAY_MS);
  });

  it("falls back to marking the root when a page has no eligible blocks", () => {
    const root = createRoot(`<h1>只有标题</h1>`);
    const items = staggerReveal(root);
    expect(items).toEqual([root]);
    expect(root).toHaveClass(PAGE_REVEAL_CLASS);
    expect(root.style.getPropertyValue(PAGE_REVEAL_INDEX_VAR)).toBe("0");
  });

  it("returns an empty list for a missing root", () => {
    expect(staggerReveal(null)).toEqual([]);
    expect(staggerReveal(undefined)).toEqual([]);
    expect(() => resetPageReveal(null)).not.toThrow();
  });

  it("marks final blocks as soon as loading disappears without waiting for a settle timer", async () => {
    const root = createRoot(`
      <div class="panel" role="status" data-page-loading="true"><span>正在加载…</span></div>
    `);
    const stop = bindPageReveal(root);
    expect(root.querySelector(`.${PAGE_REVEAL_CLASS}`)).toBeNull();

    root.innerHTML = `
      <div class="page">
        <div class="notice" role="status">写面当前关闭，仅可查看配置</div>
        <header><h1>运行总览</h1></header>
        <section><article class="panel" style="border: 1px solid #111">面板</article></section>
      </div>
    `;
    // MutationObserver 在微任务中触发；不应等待防抖/稳定计时器。
    await Promise.resolve();

    const items = Array.from(root.querySelectorAll<HTMLElement>(`.${PAGE_REVEAL_CLASS}`));
    expect(items.map((item) => item.tagName)).toEqual(["DIV", "HEADER", "SECTION"]);
    expect(items.map((item) => item.style.getPropertyValue(PAGE_REVEAL_INDEX_VAR))).toEqual([
      "0",
      "1",
      "2",
    ]);

    // 动画已开始后的局部 DOM 更新不应重放整页进入动画。
    const late = document.createElement("div");
    late.className = "late";
    root.querySelector(".page")?.appendChild(late);
    await Promise.resolve();
    expect(late.classList.contains(PAGE_REVEAL_CLASS)).toBe(false);
    expect(items.every((item) => item.classList.contains(PAGE_REVEAL_CLASS))).toBe(true);
    stop();
  });

  it("does not treat inline status alerts or spinners as blocking page loading", async () => {
    const root = createRoot(`
      <div class="page">
        <div class="notice" role="status">配置可以查看，但保存操作需要先启用 web 写面。</div>
        <span class="spinner" role="status" aria-label="正在刷新"></span>
        <header><h1>模型与检索</h1></header>
        <section><article class="panel" style="border: 1px solid #111">面板</article></section>
      </div>
    `);
    const stop = bindPageReveal(root);

    const items = Array.from(root.querySelectorAll<HTMLElement>(`.${PAGE_REVEAL_CLASS}`));
    expect(items.map((item) => item.tagName)).toEqual(["DIV", "HEADER", "SECTION"]);
    expect(items.map((item) => item.style.getPropertyValue(PAGE_REVEAL_DELAY_VAR))).toEqual([
      "0ms",
      "50ms",
      "100ms",
    ]);

    // 首帧没有加载态时只播放一次，后续异步填充不应触发重播。
    const late = document.createElement("div");
    late.className = "late";
    root.querySelector(".page")?.appendChild(late);
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(late.classList.contains(PAGE_REVEAL_CLASS)).toBe(false);
    expect(items.every((item) => item.classList.contains(PAGE_REVEAL_CLASS))).toBe(true);
    stop();
  });
});
