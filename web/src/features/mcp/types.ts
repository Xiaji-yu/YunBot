export type McpTransport = "http" | "sse" | "stdio";

export interface McpServer {
  id: string;
  revision: string;
  name: string;
  transport: McpTransport;
  enabled: boolean;
  endpoint: string;
  header_names: string[];
  token_set: boolean;
  command: string;
  args: string[];
  env_names: string[];
  cwd: string;
  connect_timeout: number;
  read_timeout: number;
  reconnect_initial: number;
  reconnect_max: number;
  allowed_roots: string[];
  sampling_enabled: boolean;
  elicitation_enabled: boolean;
}

export interface McpServerInput {
  id: string;
  name: string;
  transport: McpTransport;
  enabled: boolean;
  url?: string;
  token?: string;
  headers?: Record<string, string>;
  env?: Record<string, string>;
  command?: string;
  args?: string[];
  cwd?: string;
  allowed_roots: string[];
  connect_timeout: number;
  read_timeout: number;
  reconnect_initial: number;
  reconnect_max: number;
  sampling_enabled: boolean;
  elicitation_enabled: boolean;
}

export interface McpRuntimeStatus {
  connected: boolean;
  tools: number;
  resources: number;
  prompts: number;
  [key: string]: unknown;
}

export interface McpSettings {
  effective: "boot";
  servers: McpServer[];
  runtime: Record<string, McpRuntimeStatus>;
  degraded: boolean;
  error?: string;
}

export interface McpMutationInput {
  action: "save" | "delete" | "test";
  expected_exists: boolean;
  expected_rev: string | null;
  id?: string;
  server?: McpServerInput;
  clear_token?: boolean;
  clear_headers?: boolean;
  clear_env?: boolean;
  allow_stdio_test?: boolean;
  confirm_token?: string;
  confirm_nonce?: string;
}

export interface McpConfirmation {
  need_confirm: true;
  confirm_token: string;
  confirm_nonce: string;
  expires_in: number;
  action: McpMutationInput["action"];
  preview: Record<string, unknown>;
}

export interface McpWriteResult {
  ok: true;
  action: "save" | "delete";
  backup: string | null;
  restart_required: true;
  servers: McpServer[];
}

export interface McpTestResult {
  ok: boolean;
  detail: string;
  status: McpRuntimeStatus;
}

export type McpMutationResult = McpConfirmation | McpWriteResult | McpTestResult;
