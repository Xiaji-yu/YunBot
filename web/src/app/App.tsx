import { useState } from "react";
import {
  createBrowserRouter,
  Navigate,
  Outlet,
  RouterProvider,
  useLocation,
  type RouteObject,
} from "react-router-dom";
import { QueryClientProvider } from "@tanstack/react-query";
import { ToastProvider } from "../components/Toast";
import { AuthProvider, useAuth } from "../features/auth/AuthProvider";
import { ChangePasswordPage } from "../features/auth/ChangePasswordPage";
import { LoginPage } from "../features/auth/LoginPage";
import { ModelsPage } from "../features/models/ModelsPage";
import { OverviewPage } from "../features/overview/OverviewPage";
import { SettingsPage } from "../features/settings/SettingsPage";
import { SpeechPage } from "../features/speech/SpeechPage";
import { McpPage } from "../features/mcp/McpPage";
import { PersonaPage } from "../features/persona/PersonaPage";
import { CronPage } from "../features/automation/cron/CronPage";
import { NudgePage } from "../features/automation/nudge/NudgePage";
import { MemoryPage } from "../features/memory/MemoryPage";
import { GroupsPage } from "../features/groups/GroupsPage";
import { BackupPage } from "../features/backup/BackupPage";
import { LogsPage } from "../features/logs/LogsPage";
import {
  clearPrefilledToken,
  consumeTokenFragment,
  readSession,
} from "../lib/session";
import { AppShell } from "./AppShell";
import { ErrorBoundary } from "./ErrorBoundary";
import { NAV_GROUPS } from "./navigation";
import { PlaceholderPage } from "./PlaceholderPage";
import { queryClient } from "./queryClient";

function RequireAuth() {
  const { session, mustChangePassword } = useAuth();
  const location = useLocation();
  if (!session) {
    return (
      <Navigate
        to="/login"
        replace
        state={{ from: `${location.pathname}${location.search}` }}
      />
    );
  }
  if (mustChangePassword && location.pathname !== "/change-password") {
    return (
      <Navigate
        to="/change-password"
        replace
        state={{ from: `${location.pathname}${location.search}` }}
      />
    );
  }
  return <Outlet />;
}

function pageFor(path: string) {
  switch (path) {
    case "/overview":
      return <OverviewPage />;
    case "/settings":
      return <SettingsPage />;
    case "/settings/models":
      return <ModelsPage />;
    case "/settings/speech":
      return <SpeechPage />;
    case "/settings/mcp":
      return <McpPage />;
    case "/settings/persona":
      return <PersonaPage />;
    case "/settings/advanced":
      return <SettingsPage />;
    case "/automation/cron":
      return <CronPage />;
    case "/automation/nudge":
      return <NudgePage />;
    case "/data/memory":
      return <MemoryPage />;
    case "/data/groups":
      return <GroupsPage />;
    case "/data/backup":
      return <BackupPage />;
    case "/system/logs":
      return <LogsPage />;
    default:
      return <PlaceholderPage />;
  }
}

export const appRoutes: RouteObject[] = [
  { path: "/login", element: <LoginPage /> },
  {
    element: <RequireAuth />,
    children: [
      { index: true, element: <Navigate to="/overview" replace /> },
      { path: "change-password", element: <ChangePasswordPage /> },
      {
        element: <AppShell />,
        children: [
          { path: "settings", element: <SettingsPage /> },
          ...NAV_GROUPS.flatMap((group) =>
            group.items.flatMap((item) =>
              [item, ...(item.children ?? [])].map((route) => ({
                path: route.to.slice(1),
                element: pageFor(route.to),
              })),
            ),
          ),
          { path: "*", element: <PlaceholderPage /> },
        ],
      },
    ],
  },
];

export default function App() {
  const [router] = useState(() =>
    createBrowserRouter(appRoutes, { basename: "/agent-beta" }),
  );
  consumeTokenFragment();
  if (readSession()) clearPrefilledToken();
  return (
    <ErrorBoundary>
      <QueryClientProvider client={queryClient}>
        <ToastProvider>
          <AuthProvider>
            <RouterProvider router={router} />
          </AuthProvider>
        </ToastProvider>
      </QueryClientProvider>
    </ErrorBoundary>
  );
}
