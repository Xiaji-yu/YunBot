export type CronKind = "agent_turn" | "reminder";

export type CronFreq =
  | "once"
  | "daily"
  | "weekly"
  | "weekdays"
  | "weekends"
  | "odd"
  | "even"
  | "monthly"
  | "custom";

export interface CronTargetRunState {
  status?: string;
  errorType?: string;
  [key: string]: unknown;
}

export interface CronLastRun {
  status?: string;
  targets?: Record<string, CronTargetRunState> | CronTargetRunState[] | null;
  [key: string]: unknown;
}

export interface CronJobMetadata {
  id: string;
  name: string;
  enabled: boolean;
  cron: string;
  tz?: string | null;
  channel?: string;
  to: string;
  targets?: string[];
  delete_after_run: boolean;
  trusted: boolean;
  message_len?: number | null;
  last_run_at_ms?: number | null;
  last_status?: string;
  last_run?: CronLastRun | null;
  next_run_at_ms?: number | null;
  owner?: string | null;
  once_at_ms?: number | null;
  revision: string;
}

export interface CronAgentTurnDetail extends CronJobMetadata {
  kind: "agent_turn";
  target: string;
  message: string;
}

export interface CronReminderMetadata {
  id: string | number;
  kind: string;
  cron?: string;
  target: string;
  owner?: string | null;
  enabled?: boolean;
  next_run?: number | null;
  once_at_ms?: number | null;
  tz?: string | null;
  revision: string;
}

export interface CronReminderDetail extends CronReminderMetadata {
  kind: "reminder";
  schedule_kind: string;
  name: string;
  message: string;
  params: Record<string, unknown>;
  targets: string[];
  delete_after_run: boolean;
  trusted: false;
}

export type CronDetail = CronAgentTurnDetail | CronReminderDetail;

export interface CronListData {
  jobs: CronJobMetadata[];
  reminders: CronReminderMetadata[];
  errors: string[];
  default_owner: string;
  superusers: string[];
  default_tz?: string;
}

export interface CronPayload {
  id?: string;
  kind: CronKind;
  name: string;
  message: string;
  target?: string;
  targets?: string[];
  freq: CronFreq;
  time?: string;
  date?: string;
  weekdays?: number[];
  day?: number;
  cron?: string;
  trusted?: boolean;
  owner?: string;
  enabled?: boolean;
  delete_after_run?: boolean;
  once_at_ms?: number | null;
  tz?: string;
  revision?: string;
  params?: Record<string, unknown>;
}

export interface CronPreview {
  name: string;
  kind: string;
  cron: string;
  next_run_text: string;
  target: string;
  trusted: boolean;
  enabled: boolean;
  summary: string;
  delete_after_run: boolean;
  revision: string;
  tz?: string;
}

export interface CronPreviewResponse {
  need_confirm: true;
  confirm_token: string;
  confirm_nonce: string;
  expires_in: number;
  revision: string;
  preview: CronPreview;
}

export interface CronSaveResult {
  ok: true;
  id: string;
  kind: string;
}

export interface CronToggleResult {
  ok: true;
  enabled: boolean;
}

export interface CronDeleteResult {
  ok: true;
}

export interface CronRunResult {
  ok: true;
  message?: string;
  run_id?: string;
}

export type CronPreviewInput =
  | CronPayload
  | { action: "toggle"; kind: "agent_turn"; id: string; enabled: boolean; revision?: string }
  | { action: "run"; kind: "agent_turn"; id: string; revision?: string }
  | { action: "delete"; kind: CronKind; id: string; revision?: string };

export type CronConfirmInput =
  | {
      action: "save";
      payload: CronPayload;
      confirm_token: string;
      confirm_nonce: string;
      revision?: string;
    }
  | {
      action: "toggle";
      kind: "agent_turn";
      id: string;
      enabled: boolean;
      confirm_token: string;
      confirm_nonce: string;
      revision?: string;
    }
  | {
      action: "run";
      id: string;
      confirm_token: string;
      confirm_nonce: string;
      revision?: string;
    }
  | {
      action: "delete";
      kind: CronKind;
      id: string;
      confirm_token: string;
      confirm_nonce: string;
      revision?: string;
    };

export interface CronConfirmResult {
  save?: CronSaveResult;
  toggle?: CronToggleResult;
  delete?: CronDeleteResult;
  run?: CronRunResult;
}
