export interface PersonaSummary {
  name: string;
  description: string;
  default: boolean;
  effective_default: boolean;
  revision: string | null;
  mtime: number | null;
}

export interface PersonaDetail {
  name: string;
  description: string;
  default: boolean;
  effective_default: boolean;
  revision: string | null;
  body: string;
}

export interface PersonaListResponse {
  personas: PersonaSummary[];
  dir: string | null;
  write_enabled: boolean;
  group_personas: Array<{ group_id: string; persona: string }>;
  known_groups: string[];
  effective_default_known: boolean;
  effective_default: string | null;
}

export interface PersonaSaveInput {
  name: string;
  description: string;
  body: string;
  default: boolean;
  confirm_token?: string;
  confirm_nonce?: string;
}

export interface PersonaGroupInput {
  action: "save" | "delete";
  group_id: string;
  persona?: string;
  confirm_token?: string;
  confirm_nonce?: string;
}

export type PersonaMutationInput =
  | { kind: "save"; payload: PersonaSaveInput }
  | { kind: "delete"; payload: { name: string; confirm_token?: string; confirm_nonce?: string } }
  | { kind: "group"; payload: PersonaGroupInput };

export interface PersonaConfirmation {
  need_confirm: true;
  confirm_token: string;
  confirm_nonce: string;
  expires_in: number;
  action: "save" | "delete";
  preview: Record<string, unknown>;
}

export interface PersonaSaveResult {
  ok: true;
  action: "save";
  name: string;
  backup: string | null;
}

export interface PersonaDeleteResult {
  ok: true;
  action: "delete";
  name: string;
  backup?: string | null;
}

export interface PersonaGroupResult {
  ok: true;
  action: "save" | "delete";
  group_id: string;
  persona?: string;
}

export type PersonaMutationResult =
  | PersonaConfirmation
  | PersonaSaveResult
  | PersonaDeleteResult
  | PersonaGroupResult;
