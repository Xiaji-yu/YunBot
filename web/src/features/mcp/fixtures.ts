import type { SettingsPayload } from "../../lib/api/types";
import { createSettingsFixture } from "../../test/fixtures";
import type { McpServer } from "./types";

export function mcpServerFixture(overrides: Partial<McpServer> = {}): McpServer {
  return {
    id: "blog",
    revision: "c".repeat(64),
    name: "Blog",
    transport: "http",
    enabled: true,
    endpoint: "https://mcp.example.test/server",
    header_names: ["X-API-Key"],
    token_set: true,
    command: "",
    args: [],
    env_names: [],
    cwd: "",
    connect_timeout: 10,
    read_timeout: 120,
    reconnect_initial: 1,
    reconnect_max: 60,
    allowed_roots: [],
    sampling_enabled: true,
    elicitation_enabled: true,
    ...overrides,
  };
}

export function mcpSettingsFixture(overrides: Partial<SettingsPayload> = {}): SettingsPayload {
  const server = mcpServerFixture();
  return createSettingsFixture({
    mcp: {
      effective: "boot",
      servers: [server],
      runtime: {
        blog: { connected: true, tools: 3, resources: 1, prompts: 0 },
      },
      degraded: false,
    },
    ...overrides,
  });
}
