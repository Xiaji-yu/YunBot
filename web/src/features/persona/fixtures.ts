import type { PersonaDetail, PersonaListResponse } from "./types";

export function personaListFixture(overrides: Partial<PersonaListResponse> = {}): PersonaListResponse {
  return {
    personas: [
      {
        name: "assistant",
        description: "默认工程助理",
        default: true,
        effective_default: true,
        revision: "a".repeat(64),
        mtime: 1_800_000_000,
      },
      {
        name: "writer",
        description: "写作与编辑人格",
        default: false,
        effective_default: false,
        revision: "b".repeat(64),
        mtime: 1_799_000_000,
      },
    ],
    dir: "/tmp/personas",
    write_enabled: true,
    group_personas: [{ group_id: "123456789", persona: "writer" }],
    known_groups: ["123456789", "987654321"],
    effective_default_known: true,
    effective_default: "assistant",
    ...overrides,
  };
}

export function personaDetailFixture(overrides: Partial<PersonaDetail> = {}): PersonaDetail {
  return {
    name: "writer",
    description: "写作与编辑人格",
    default: false,
    effective_default: false,
    revision: "b".repeat(64),
    body: "你是一位谨慎的写作编辑。",
    ...overrides,
  };
}
