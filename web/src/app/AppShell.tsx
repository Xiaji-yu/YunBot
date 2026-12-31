import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { Button } from "../components/Button";
import { Drawer } from "../components/Drawer";
import { ThemeToggle } from "../components/ThemeToggle";
import { Tooltip } from "../components/Tooltip";
import { useToast } from "../components/Toast";
import { useAuth } from "../features/auth/AuthProvider";
import { useSettingsQuery } from "../features/settings/queries";
import {
  DEDICATED_SETTING_CLUSTERS,
  MOBILE_PRIMARY,
  NAV_GROUPS,
  PAGE_META,
  SETTING_CLUSTER_GROUPS,
} from "./navigation";
import styles from "./AppShell.module.css";
import { NavIcon } from "./NavIcon";
import { NavigationGuard } from "../lib/navigationGuard";
import { bindPageReveal, resetPageReveal } from "../lib/pageReveal";
import { playSiteReveal } from "../lib/siteReveal";

function ConfigSettingsNav({ onNavigate }: { onNavigate?: () => void }) {
  const location = useLocation();
  const navId = useId();
  const search = new URLSearchParams(location.search);
  const activeCluster =
    location.pathname === "/settings" ? search.get("cluster") ?? "" : "";
  const activeHidden = Boolean(activeCluster) && DEDICATED_SETTING_CLUSTERS.has(activeCluster);
  const activeGroup = activeHidden
    ? ""
    : SETTING_CLUSTER_GROUPS.find((group) => group.ids.includes(activeCluster))?.label ??
      (activeCluster ? "其他" : "");
  const [openGroups, setOpenGroups] = useState<Record<string, boolean>>(() =>
    activeGroup ? { [activeGroup]: true } : {},
  );
  const shouldLoad = Boolean(activeGroup) || Object.values(openGroups).some(Boolean);
  const settings = useSettingsQuery(undefined, shouldLoad);
  const loaded = Boolean(settings.data);
  const clusters = settings.data?.clusters ?? [];
  const visibleClusters = clusters.filter(
    (cluster) => !DEDICATED_SETTING_CLUSTERS.has(cluster.id),
  );
  const groupedIds = new Set<string>();
  const clusterGroups = SETTING_CLUSTER_GROUPS.map((group) => {
    const entries = visibleClusters.filter((cluster) => group.ids.includes(cluster.id));
    entries.forEach((cluster) => groupedIds.add(cluster.id));
    return { label: group.label, entries };
  });
  const otherClusters = visibleClusters.filter((cluster) => !groupedIds.has(cluster.id));
  if (otherClusters.length > 0) {
    clusterGroups.push({ label: "其他", entries: otherClusters });
  }
  const displayGroups = loaded
    ? clusterGroups.filter((group) => group.entries.length > 0)
    : SETTING_CLUSTER_GROUPS.map((group) => ({
        label: group.label,
        entries: [] as typeof visibleClusters,
      }));

  function clusterHref(clusterId: string) {
    const next = new URLSearchParams(search);
    next.set("cluster", clusterId);
    const query = next.toString();
    return `/settings?${query}`;
  }

  function toggleGroup(label: string) {
    setOpenGroups((previous) => ({ ...previous, [label]: !previous[label] }));
  }

  return (
    <>
      {displayGroups.map((group, index) => {
        const open = Boolean(openGroups[group.label]);
        const submenuId = `${navId}-${group.label}`;
        return (
          <div key={group.label} className={styles.navTree}>
            <button
              type="button"
              className={`${styles.navItem} ${styles.navItemButton}`}
              aria-expanded={open}
              aria-controls={submenuId}
              onClick={() => toggleGroup(group.label)}
            >
              <span className={styles.code} aria-hidden="true">
                {String(index + 1).padStart(2, "0")}
              </span>
              <span>{group.label}</span>
              <span
                className={`${styles.navChevron} ${open ? styles.navChevronOpen : ""}`}
                aria-hidden="true"
              >
                ›
              </span>
            </button>
            {open ? (
              <div id={submenuId} className={`${styles.navSub} ${styles.navSubOpen}`}>
                <div className={styles.navSubInner}>
                  {!loaded ? (
                    <span className={styles.navHint}>
                      {settings.isError ? "配置分组读取失败" : "读取功能簇…"}
                    </span>
                  ) : (
                    group.entries.map((cluster) => (
                      <Link
                        key={cluster.id}
                        to={clusterHref(cluster.id)}
                        onClick={onNavigate}
                        aria-label={cluster.title}
                        aria-current={activeCluster === cluster.id ? "page" : undefined}
                        className={`${styles.navClusterItem} ${
                          activeCluster === cluster.id ? styles.active : ""
                        }`}
                      >
                        <span>{cluster.title}</span>
                        <small aria-hidden="true">{cluster.total}</small>
                      </Link>
                    ))
                  )}
                </div>
              </div>
            ) : null}
          </div>
        );
      })}
    </>
  );
}

function NavGroups({ onNavigate }: { onNavigate?: () => void }) {
  const location = useLocation();
  const activeCluster =
    location.pathname === "/settings"
      ? new URLSearchParams(location.search).get("cluster") ?? ""
      : "";
  return (
    <nav className={styles.nav} aria-label="主导航">
      {NAV_GROUPS.map((group) => (
        <div key={group.label} className={styles.navGroup}>
          {group.label !== "工作台" && <div className={styles.groupLabel}>{group.label}</div>}
          {group.items.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              aria-label={item.label}
              onClick={onNavigate}
              className={({ isActive }) =>
                `${styles.navItem} ${isActive ? styles.active : ""}`
              }
            >
              <span className={styles.code} aria-hidden="true">{item.code}</span>
              <span>{item.label}</span>
            </NavLink>
          ))}
          {group.label === "配置" ? (
            <>
              <div className={styles.navDivider} aria-hidden="true" />
              <ConfigSettingsNav
                key={`${location.pathname}|${activeCluster}`}
                onNavigate={onNavigate}
              />
            </>
          ) : null}
        </div>
      ))}
    </nav>
  );
}

function MobilePrimary({
  onNavigate,
  onMore,
}: {
  onNavigate: () => void;
  onMore: () => void;
}) {
  return (
    <nav
      className={styles.bottomNav}
      aria-label="移动端主导航"
      data-site-reveal-block="bottom-nav"
    >
      {MOBILE_PRIMARY.map((item) => (
        <NavLink
          key={item.to}
          to={item.to}
          end={item.end}
          aria-label={item.label}
          onClick={onNavigate}
          className={({ isActive }) =>
            `${styles.bottomItem} ${isActive ? styles.active : ""}`
          }
        >
          <NavIcon code={item.code} />
          <span>{item.label}</span>
        </NavLink>
      ))}
      <button type="button" className={styles.bottomItem} onClick={onMore}>
        <NavIcon code="more" />
        <span>更多</span>
      </button>
    </nav>
  );
}

export function AppShell() {
  const location = useLocation();
  const navigate = useNavigate();
  const { logout, justLoggedIn, acknowledgeLoginReveal } = useAuth();
  const { toast } = useToast();
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);
  const meta = PAGE_META.get(location.pathname);
  const mounted = useRef(false);
  const shellRef = useRef<HTMLDivElement>(null);
  const routeViewRef = useRef<HTMLDivElement>(null);
  // 功能簇切换只改变 /settings 的查询参数；把它纳入进入动效的重放键，
  // 其余查询参数（如搜索词、刷新参数）变化仍不重复播放。
  const revealKey =
    location.pathname === "/settings"
      ? `${location.pathname}?cluster=${new URLSearchParams(location.search).get("cluster") ?? ""}`
      : location.pathname;
  // 登录成功后的首次挂载播放一次线条构建；后续路由切换回到 pageReveal。
  const loginRevealPendingRef = useRef(justLoggedIn);
  const loginRevealKeyRef = useRef(revealKey);

  useEffect(() => {
    document.title = meta
      ? `${meta.title} · YunBot 控制台`
      : "控制台 · YunBot 控制台";
    if (!mounted.current) {
      mounted.current = true;
      return;
    }
    const main = document.getElementById("main-content");
    main?.focus({ preventScroll: true });
  }, [location.pathname, meta]);

  useLayoutEffect(() => {
    const view = routeViewRef.current;
    if (!view) return;
    if (loginRevealPendingRef.current && revealKey === loginRevealKeyRef.current) {
      acknowledgeLoginReveal();
      const shell = shellRef.current;
      if (!shell) {
        loginRevealPendingRef.current = false;
        return;
      }
      return playSiteReveal({
        shell,
        routeView: view,
        onDone: () => {
          loginRevealPendingRef.current = false;
        },
      });
    }
    loginRevealPendingRef.current = false;
    const stopReveal = bindPageReveal(
      view,
      revealKey.startsWith("/settings")
        ? { stepMs: 35, maxDelayMs: 900 }
        : undefined,
    );
    return () => {
      stopReveal();
      resetPageReveal(view);
    };
  }, [revealKey, acknowledgeLoginReveal]);

  async function onLogout() {
    if (loggingOut) return;
    setLoggingOut(true);
    try {
      await logout();
      toast("已退出登录。", "success");
      navigate("/login", { replace: true });
    } catch {
      toast("退出失败，请检查连接后重试。", "error");
    } finally {
      setLoggingOut(false);
    }
  }

  return (
    <div className={styles.shell} ref={shellRef}>
      <a className={styles.skipLink} href="#main-content">跳到主要内容</a>
      <aside className={styles.sidebar} data-site-reveal-block="sidebar">
        <div className={styles.brand}>
          <span className={styles.brandMark} aria-hidden="true">Y</span>
          <strong>YunBot</strong>
        </div>
        <div className={styles.sidebarScroll}>
          <NavGroups />
        </div>
        <div className={styles.sidebarFooter}>
          <span className={styles.statusDot} aria-hidden="true" />
          <div>
            <strong>安全会话已建立</strong>
            <span>沿用旧版 API 鉴权契约</span>
          </div>
        </div>
      </aside>

      <div className={styles.workspace}>
        <header className={styles.topbar} data-site-reveal-block="topbar">
          <div className={styles.topbarTitle}>
            <button
              type="button"
              className={styles.menuButton}
              aria-label="打开导航"
              onClick={() => setDrawerOpen(true)}
            >
              <NavIcon code="menu" />
            </button>
            <div className={styles.topbarCopy}>
              <span className={`${styles.breadcrumb} mono`}>YunBot /</span>
              <span className={styles.topbarMeta}>{meta?.code ?? "00"} / BETA</span>
              <strong>{meta?.title ?? "控制台"}</strong>
            </div>
          </div>
          <div className={styles.topbarActions}>
            <div className={styles.themeSlot}>
              <ThemeToggle />
            </div>
            <Tooltip
              label="新版 beta 与旧版并行，不自动替换旧入口。"
              placement="bottom"
            >
              <button type="button" className={styles.betaBadge}>
                新版 beta
              </button>
            </Tooltip>
            <Link
              className={styles.passwordLink}
              to="/change-password"
              state={{ from: `${location.pathname}${location.search}` }}
            >
              修改密码
            </Link>
            <a className={styles.oldLink} href="/agent-web/">返回旧版</a>
            <Button variant="ghost" onClick={onLogout} disabled={loggingOut}>
              {loggingOut ? "退出中…" : "退出登录"}
            </Button>
          </div>
        </header>

        <main id="main-content" className={styles.main} tabIndex={-1}>
          <div className={styles.cadFrame} data-cad="true" aria-hidden="true">
            <span className={styles.cadRulerTop} />
            <span className={styles.cadRulerRight} />
            <span className={styles.cadRulerBottom} />
            <span className={styles.cadRulerLeft} />
            <span className={styles.cadLabelX}>
              DWG {meta?.code ?? "00"} · SCALE 1:1 · GRID 32
            </span>
            <span className={styles.cadLabelY}>Y / REV A</span>
            <span className={styles.cadOrigin} />
          </div>
          <div
            key={location.pathname}
            ref={routeViewRef}
            className={styles.routeView}
          >
            <Outlet />
          </div>
        </main>
      </div>

      <MobilePrimary
        onNavigate={() => setDrawerOpen(false)}
        onMore={() => setDrawerOpen(true)}
      />

      <NavigationGuard />

      <Drawer
        open={drawerOpen}
        title="导航"
        side="left"
        onClose={() => setDrawerOpen(false)}
      >
        <NavGroups onNavigate={() => setDrawerOpen(false)} />
        <Link
          className={styles.drawerLink}
          to="/change-password"
          state={{ from: `${location.pathname}${location.search}` }}
          onClick={() => setDrawerOpen(false)}
        >
          修改密码
        </Link>
        <div className={styles.drawerTheme}>
          <ThemeToggle />
        </div>
        <div className={styles.drawerFooter}>
          <a href="/agent-web/" aria-label="返回旧版">← 返回旧版</a>
          <Button variant="ghost" onClick={onLogout} disabled={loggingOut}>
            退出登录
          </Button>
        </div>
      </Drawer>
    </div>
  );
}
