import type {
  LogFileInfo,
  LogFilesResponse,
  LogLine,
  LogWindowResponse,
} from "./types";

export function createLogLine(overrides: Partial<LogLine> = {}): LogLine {
  return {
    ts: "2026-12-26 08:00:00,000",
    level: "INFO",
    logger: "agentcore.web",
    msg: "loaded configuration",
    ...overrides,
  };
}

export const logLinesFixture: LogLine[] = [
  createLogLine({
    ts: "2026-12-26 08:00:00,000",
    level: "INFO",
    logger: "agentcore.bootstrap",
    msg: "server started",
  }),
  createLogLine({
    ts: "2026-12-26 08:00:01,000",
    level: "WARNING",
    logger: "agentcore.llm",
    msg: "retry scheduled after timeout",
  }),
  createLogLine({
    ts: "2026-12-26 08:00:02,000",
    level: "ERROR",
    logger: "agentcore.delivery",
    msg: "send failed: connection reset",
  }),
];

export const logFilesFixture: LogFilesResponse = {
  generated_at: 1798243200,
  files: [
    {
      name: "agent.log",
      size: 182340,
      mtime: 1798243190,
      current: true,
    },
    {
      name: "agent.log.2026-12-25",
      size: 912840,
      mtime: 1798156800,
      current: false,
    },
  ],
  errors: [],
};

export function createLogFilesFixture(
  overrides: Partial<LogFilesResponse> = {},
): LogFilesResponse {
  return {
    ...logFilesFixture,
    files: (overrides.files ?? logFilesFixture.files).map((file) => ({ ...file })),
    errors: overrides.errors ? [...overrides.errors] : [],
    ...overrides,
  };
}

export function createLogFile(overrides: Partial<LogFileInfo> = {}): LogFileInfo {
  return {
    name: "agent.log",
    size: 182340,
    mtime: 1798243190,
    current: true,
    ...overrides,
  };
}

export function createLogWindowFixture(
  overrides: Partial<LogWindowResponse> = {},
): LogWindowResponse {
  return {
    file: "agent.log",
    lines: logLinesFixture.map((line) => ({ ...line })),
    errors: [],
    generated_at: 1798243200,
    size: 182340,
    start_offset: 161956,
    end_offset: 182340,
    returned: 3,
    reset: false,
    truncated: false,
    ...overrides,
  };
}
