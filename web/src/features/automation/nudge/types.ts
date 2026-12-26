export interface NudgeConfig {
  enabled: boolean;
  targets: string[];
  quiet_start: string;
  quiet_end: string;
  late_night_after: string;
  late_night_extra_seconds: number;
  min_idle_seconds: number;
  first_min_seconds: number;
  first_max_seconds: number;
  second_delay_seconds: number;
  goodbye_after_days: number;
  max_unanswered: number;
  busy_pause_seconds: number;
  daily_cap_normal: number;
  max_daily_total: number;
  max_chars: number;
  nickname: string;
  tick_seconds: number;
  hot_topics: boolean;
  hot_poll_hours: number;
  hot_tech_queries: string[];
  hot_general_queries: string[];
  hot_domain_terms: string[];
  hot_major_terms: string[];
  hot_banned_terms: string[];
  hot_source_blacklist: string[];
  hot_break_score: number;
  hot_candidate_score: number;
  hot_override_score: number;
  breaking_override_cap: number;
  hot_candidate_ttl_hours: number;
  hot_dedupe_days: number;
  hot_break_dedupe_hours: number;
  hot_max_results: number;
  hot_max_polls_per_day: number;
  hot_tech_weight: number;
  hot_general_weight: number;
  memory_events: boolean;
  event_lookahead_days: number;
  event_max_pending: number;
  event_followup_hours: number;
  event_words: string[];
  retry_delay_seconds?: number;
  max_retry_delay_seconds?: number;
  max_failures?: number;
}

export type NudgeConfigPayload = Partial<NudgeConfig> & Record<string, unknown>;

export interface NudgeTargetStatus {
  target: string;
  enabled?: boolean;
  next_run?: number | null;
  last_kind?: string | null;
  last_sent_at?: number | null;
  unanswered?: number | null;
  pause_until?: number | null;
  paused_until_user?: boolean | null;
  last_skip_reason?: string | null;
  disabled_reason?: string | null;
  counts?: Record<string, unknown> | null;
  failures?: number | Record<string, unknown> | null;
}

export interface NudgeHotspot {
  enabled?: boolean;
  last_poll?: number | null;
  pending?: number | null;
  breaking?: number | null;
  week?: string | null;
  polls_today?: number | null;
}

export type NudgeEvent = Record<string, unknown>;

export interface NudgeListData {
  available: boolean;
  revision: string;
  config: NudgeConfig;
  file_config?: NudgeConfig;
  env_overrides?: string[];
  targets: NudgeTargetStatus[];
  hotspot: NudgeHotspot;
  events: NudgeEvent[];
}

export interface NudgeSavePreview {
  enabled: boolean;
  targets: string[];
  target: string;
  revision: string;
  quiet: string;
  hot_topics: boolean;
  memory_events: boolean;
  max_chars: number;
  env_overrides?: string[];
}

export interface NudgeSavePreviewResponse {
  need_confirm: true;
  confirm_token: string;
  confirm_nonce: string;
  expires_in: number;
  action: "save";
  revision: string;
  preview: NudgeSavePreview;
}

export interface NudgeSaveResult {
  ok: true;
  backup: string | null;
  revision?: string;
}

export type NudgeRunKind = "normal" | "goodbye";

export interface NudgeRunPreviewResponse {
  need_confirm: true;
  confirm_token: string;
  confirm_nonce: string;
  expires_in: number;
  action: "run";
  revision: string;
  preview: { kind: NudgeRunKind; target: string; revision: string };
}

export interface NudgeRunResult {
  ok: true;
  result: string;
  target?: string;
  revision?: string;
}

export interface NudgeSaveInput {
  config: NudgeConfigPayload;
  confirm_token?: string;
  confirm_nonce?: string;
  revision?: string;
}

export interface NudgeRunInput {
  kind: NudgeRunKind;
  target?: string;
  revision?: string;
  confirm_token?: string;
  confirm_nonce?: string;
}
