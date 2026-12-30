export interface LoginResponse {
  session: string;
  expires_in: number;
  must_change_password?: boolean;
}

export interface ChangePasswordResponse {
  ok: boolean;
  session: string;
  expires_in: number;
  must_change_password?: boolean;
}

export interface LogoutResponse {
  ok: boolean;
}

export interface ApiErrorBody {
  detail?: string;
}

export type JsonScalar = string | number | boolean | null;
export type SettingValue = JsonScalar | JsonScalar[];
export type SettingKind = "bool" | "int" | "float" | "csv" | "str";
export type SettingScope = "env" | "yaml";
export type Effective = "live" | "boot";

export interface ModelStatus {
  active: string;
  line: "primary" | "fallback" | string;
  primary: string;
  fallback: string;
  default: string;
  source: "providers" | "runtime" | "env" | string;
  active_id?: string;
  pool: string[];
  chain: string[];
}

export interface UsageBucket {
  prompt: number;
  completion: number;
  requests: number;
}

export interface UsageTotal {
  date: string;
  prompt: number;
  completion: number;
  embedding_tokens: number;
  chat_requests: number;
  embedding_requests: number;
  by_model: Record<string, UsageBucket>;
  by_route: Record<string, UsageBucket>;
  cache_read_tokens: number;
  cache_write_tokens: number;
  cache_input_tokens: number;
  cache_reported_requests: number;
  total: number;
}

export interface UsagePoint {
  date: string;
  prompt: number;
  completion: number;
  total: number;
  chat_requests: number;
  embedding_tokens: number;
  embedding_requests: number;
}

export type UsageHistory = Omit<UsageTotal, "date"> & { date?: string };

export interface OverviewBudget {
  today: UsageTotal;
  cost_today: number;
  daily_tokens: number;
  enforce: boolean;
  history: UsageHistory | null;
  series: UsagePoint[];
}

export interface UncertainOutboxEntry {
  ts: number;
  target: string;
  outcome: string;
  ref: string;
  detail: string;
}

export interface PendingOneShotJob {
  id: string;
  name: string;
  to: string;
  cron: string;
  tz: string;
  next_run_at_ms: number | null;
  last_status: string;
  overdue: boolean;
}

export interface PendingDecisions {
  errors: string[];
  outbox_uncertain: UncertainOutboxEntry[];
  budget_blocked: {
    limit: number;
    targets: Record<string, { total: number } & Record<string, number>>;
  } | null;
  one_shot_jobs: PendingOneShotJob[];
  one_shot_jobs_total: number;
  one_shot_jobs_errors: number;
}

export type RecentEvent = {
  ts: number;
  kind: string;
} & Record<string, JsonScalar>;

export interface KnowledgeBaseSummary {
  stats: Record<string, unknown>;
  describe: Record<string, unknown> | string | null;
}

export interface OverviewPayload {
  generated_at: number;
  errors: string[];
  llm: ModelStatus | null;
  bots: Array<{ self_id: string }>;
  budget: OverviewBudget | null;
  memory_backend: string | null;
  skills: Array<{ name: string; permission: string }>;
  persona_default: string | null;
  kb: KnowledgeBaseSummary | null;
  flags: { group_context: boolean; vision: boolean } | null;
  pending: PendingDecisions | null;
  recent_events: RecentEvent[];
}

export interface SettingItem {
  key: string;
  kind: SettingKind;
  group: string;
  label: string;
  description: string;
  default: SettingValue;
  value: SettingValue;
  is_set: boolean;
  live: boolean;
  writable: boolean;
  env_writable?: boolean;
  scope: SettingScope;
  secret: boolean;
  risk: string;
  warning: string;
  min?: number | null;
  max?: number | null;
  max_items?: number | null;
  item_max_len?: number | null;
  max_len?: number | null;
  cluster?: string | null;
  options: string[];
  legacy: boolean;
  rev: string;
  can_clear: boolean;
  path?: string;
}

export interface SettingsGroup {
  name: string;
  items: SettingItem[];
}

export interface SettingsCollection {
  total: number;
  secret_count?: number;
  writable: number;
  env_writable?: boolean;
  env_reason?: string | null;
  path?: string;
  error?: string | null;
  groups: SettingsGroup[];
}

export interface SettingsCluster {
  id: string;
  title: string;
  description: string;
  gate_key: string | null;
  gate_value: SettingValue;
  enabled: boolean;
  total: number;
  writable: number;
  danger: number;
  items: SettingItem[];
}

export interface LlmProvider {
  id: string;
  name: string;
  protocol: string;
  endpoint: string;
  endpoint_host: string;
  model: string;
  enabled: boolean;
  temperature: number | null;
  max_tokens: number | null;
  key_set: boolean;
  revision: string;
}

export interface SearchProvider {
  id: string;
  name: string;
  format: string;
  endpoint: string;
  endpoint_host: string;
  enabled: boolean;
  key_set: boolean;
  revision: string;
}

export interface ModelConfigPayload {
  effective: Effective;
  embedding: {
    model: string;
    dim: number;
    endpoint_set: boolean;
    key_set: boolean;
  };
  search: {
    effective: Effective;
    lang: string;
    max_results: number;
    providers: SearchProvider[];
    degraded: boolean;
    formats: Array<{ value: string; label: string; default_endpoint: string }>;
  };
}

export interface LlmSettings {
  effective: Effective;
  active: string;
  line: string;
  primary: string;
  fallback: string;
  default: string;
  source: string;
  active_id?: string;
  pool: string[];
  chain: string[];
  providers: LlmProvider[];
  protocols: Array<{ value: string; label: string }>;
}

export interface SettingsPayload {
  generated_at: number;
  errors: string[];
  write_enabled: boolean;
  env_write: {
    writable: boolean;
    reason?: string | null;
    scope?: "env";
    path?: string;
  };
  settings: SettingsCollection | null;
  config: SettingsCollection | null;
  clusters: SettingsCluster[] | null;
  llm: LlmSettings | null;
  runtime_flags: Record<string, unknown>;
  tts: Record<string, unknown>;
  budget: Record<string, unknown>;
  memory_summary: Record<string, unknown>;
  rag: Record<string, unknown>;
  backup_archive: Record<string, unknown>;
  model_config: ModelConfigPayload | null;
  mcp: Record<string, unknown>;
}

export interface SettingPreview {
  key: string;
  scope: SettingScope;
  description: string;
  kind: SettingKind;
  current_file: SettingValue;
  current_runtime: SettingValue;
  new_value: SettingValue;
  clear?: boolean;
  effective: Effective;
}

export interface SettingConfirmation {
  need_confirm: true;
  confirm_token: string;
  confirm_nonce: string;
  expires_in: number;
  key: string;
  scope: SettingScope;
  effective: Effective;
  secret: boolean;
  clear: boolean;
  warning: string;
  old: SettingValue;
  new: SettingValue;
}

export interface SettingWriteResult {
  ok: true;
  key: string;
  scope: SettingScope;
  old: SettingValue;
  new: SettingValue;
  effective: Effective;
  backup: string;
  rev: string;
}

export type LlmProviderAction =
  | "save"
  | "delete"
  | "set_active"
  | "reorder"
  | "test"
  | "models";

export type SearchProviderAction = "save" | "delete" | "reorder" | "test";

export interface ProviderConfirmation {
  need_confirm: true;
  confirm_token: string;
  confirm_nonce: string;
  expires_in: number;
  action: LlmProviderAction | SearchProviderAction;
  preview: Record<string, unknown>;
}

export interface ProviderTestResult {
  ok: boolean;
  detail: string;
}

export interface ProviderModelsResult {
  ok: boolean;
  models: string[];
  detail: string;
}

export type LlmProviderMutationResult =
  | {
      ok: true;
      action: Exclude<LlmProviderAction, "test" | "models">;
      active?: string;
      providers?: LlmProvider[];
    }
  | ProviderTestResult
  | ProviderModelsResult;

export type SearchProviderMutationResult =
  | {
      ok: true;
      action: Exclude<SearchProviderAction, "test">;
      providers?: SearchProvider[];
    }
  | ProviderTestResult;
