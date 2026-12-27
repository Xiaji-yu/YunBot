export interface GroupStatsTopUser {
  user_id: string | number;
  nickname?: string | null;
  msgs: number;
  pct: number;
}

export interface GroupStatsWord {
  word: string;
  count: number;
}

export interface GroupStatsGroup {
  group_id: string | number;
  msgs: number;
  users: number;
  window_total: number;
  top?: GroupStatsTopUser[];
  words?: GroupStatsWord[];
  hours?: Record<string, number>;
}

export interface GroupStatsWindow {
  key: string;
  label?: string | null;
  start?: string | null;
  end?: string | null;
  groups?: GroupStatsGroup[];
}

export interface GroupStatsPayload {
  enabled?: boolean;
  window?: { start?: string | null; end?: string | null } | null;
  groups?: GroupStatsGroup[];
  windows?: GroupStatsWindow[];
  generated_at?: number | null;
  error?: string | null;
}
