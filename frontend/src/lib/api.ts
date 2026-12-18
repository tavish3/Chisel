import type {
  ChecklistItem,
  EvalMode,
  HealthResponse,
  LoginRequest,
  PresetsResponse,
  ReadinessResponse,
  RegisterRequest,
  ResumeItem,
  ResumeSessionResponse,
  RetakeCreatePayload,
  RoundType,
  SessionCreatedResponse,
  SessionCreatePayload,
  SessionDetailResponse,
  SessionListParams,
  SessionListResponse,
  SseCoachFeedbackEvent,
  SseDoneEvent,
  SseInterviewerTextEvent,
  SseSessionEndedEvent,
  SseTranscriptEvent,
  SseTtsAudioEvent,
  SseTtsFallbackEvent,
  StoryBankEntry,
  StoryCreatePayload,
  StoryUpdatePayload,
  TrendsResponse,
  User,
} from "./types";

export class ApiError extends Error {
  status: number;
  detail: unknown;

  constructor(status: number, message: string, detail?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

interface RequestOptions extends Omit<RequestInit, "body"> {
  body?: unknown;
}

export async function apiFetch<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { body, headers, ...rest } = options;
  const initHeaders = new Headers(headers);

  let serializedBody: BodyInit | undefined;
  if (body !== undefined) {
    if (body instanceof FormData || typeof body === "string") {
      serializedBody = body;
    } else {
      initHeaders.set("Content-Type", "application/json");
      serializedBody = JSON.stringify(body);
    }
  }

  const response = await fetch(path, {
    ...rest,
    headers: initHeaders,
    body: serializedBody,
    credentials: "same-origin",
  });

  if (response.status === 204) {
    return undefined as T;
  }

  const contentType = response.headers.get("content-type") ?? "";
  const isJson = contentType.includes("application/json");
  const parsed = isJson ? await response.json() : await response.text();

  if (!response.ok) {
    const detail =
      typeof parsed === "object" && parsed !== null && "detail" in parsed
        ? (parsed as { detail: unknown }).detail
        : parsed;
    const message =
      typeof detail === "string"
        ? detail
        : `Request failed with status ${response.status}`;
    throw new ApiError(response.status, message, detail);
  }

  return parsed as T;
}

export interface LiveSseHandlers {
  onTranscript?: (event: SseTranscriptEvent) => void;
  onCoachFeedback?: (event: SseCoachFeedbackEvent) => void;
  onInterviewerText?: (event: SseInterviewerTextEvent) => void;
  onTtsAudio?: (event: SseTtsAudioEvent) => void;
  onTtsFallback?: (event: SseTtsFallbackEvent) => void;
  onSessionEnded?: (event: SseSessionEndedEvent) => void;
  onDone?: (event: SseDoneEvent) => void;
}

function dispatchSseFrame(rawFrame: string, handlers: LiveSseHandlers): void {
  const lines = rawFrame.split("\n");
  let eventName = "message";
  const dataLines: string[] = [];

  for (const line of lines) {
    if (!line || line.startsWith(":")) {
      continue;
    }
    if (line.startsWith("event:")) {
      eventName = line.slice(6).trim();
    } else if (line.startsWith("data:")) {
      dataLines.push(line.slice(5).trimStart());
    }
  }

  if (dataLines.length === 0) {
    return;
  }

  const dataStr = dataLines.join("\n");
  const parsed = JSON.parse(dataStr) as unknown;

  switch (eventName) {
    case "transcript":
      handlers.onTranscript?.(parsed as SseTranscriptEvent);
      break;
    case "coach_feedback":
      handlers.onCoachFeedback?.(parsed as SseCoachFeedbackEvent);
      break;
    case "interviewer_text":
      handlers.onInterviewerText?.(parsed as SseInterviewerTextEvent);
      break;
    case "tts_audio":
      handlers.onTtsAudio?.(parsed as SseTtsAudioEvent);
      break;
    case "tts_fallback":
      handlers.onTtsFallback?.(parsed as SseTtsFallbackEvent);
      break;
    case "session_ended":
      handlers.onSessionEnded?.(parsed as SseSessionEndedEvent);
      break;
    case "done":
      handlers.onDone?.(parsed as SseDoneEvent);
      break;
    case "error": {
      const errObj =
        typeof parsed === "object" && parsed !== null
          ? (parsed as { status?: number; message?: string })
          : {};
      throw new ApiError(
        typeof errObj.status === "number" ? errObj.status : 503,
        typeof errObj.message === "string" && errObj.message
          ? errObj.message
          : "Streaming request failed.",
        parsed,
      );
    }
    default:
      break;
  }
}

export async function streamPostSse(
  path: string,
  body: BodyInit | undefined,
  handlers: LiveSseHandlers,
  signal?: AbortSignal,
): Promise<void> {
  const response = await fetch(path, {
    method: "POST",
    body,
    credentials: "same-origin",
    signal,
  });

  if (!response.ok) {
    const contentType = response.headers.get("content-type") ?? "";
    const parsed = contentType.includes("application/json")
      ? await response.json()
      : await response.text();
    const detail =
      typeof parsed === "object" && parsed !== null && "detail" in parsed
        ? (parsed as { detail: unknown }).detail
        : parsed;
    const message =
      typeof detail === "string"
        ? detail
        : `Request failed with status ${response.status}`;
    throw new ApiError(response.status, message, detail);
  }

  if (!response.body) {
    throw new Error("Streaming response body missing");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) {
      break;
    }
    buffer = (buffer + decoder.decode(value, { stream: true })).replace(/\r\n/g, "\n");
    let boundary = buffer.indexOf("\n\n");
    while (boundary !== -1) {
      const frame = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      if (frame.trim()) {
        dispatchSseFrame(frame, handlers);
      }
      boundary = buffer.indexOf("\n\n");
    }
  }

  const tail = buffer + decoder.decode();
  if (tail.trim()) {
    dispatchSseFrame(tail.replace(/\r\n/g, "\n").replace(/\r/g, "\n"), handlers);
  }
}

export const authApi = {
  me: () => apiFetch<User>("/api/auth/me"),
  login: (payload: LoginRequest) =>
    apiFetch<User>("/api/auth/login", { method: "POST", body: payload }),
  register: (payload: RegisterRequest) =>
    apiFetch<User>("/api/auth/register", { method: "POST", body: payload }),
  demo: () => apiFetch<User>("/api/auth/demo", { method: "POST" }),
  logout: () => apiFetch<{ status: string }>("/api/auth/logout", { method: "POST" }),
};

export const healthApi = {
  check: () => apiFetch<HealthResponse>("/api/health"),
};

export const presetsApi = {
  list: () => apiFetch<PresetsResponse>("/api/presets"),
};

export const resumesApi = {
  list: () => apiFetch<ResumeItem[]>("/api/resumes"),
  upload: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return apiFetch<ResumeItem>("/api/resumes/upload", { method: "POST", body: form });
  },
  remove: (id: string) => apiFetch<void>(`/api/resumes/${id}`, { method: "DELETE" }),
};

export const sessionsApi = {
  create: (payload: SessionCreatePayload) =>
    apiFetch<SessionCreatedResponse>("/api/sessions", { method: "POST", body: payload }),
  list: (params?: SessionListParams) => {
    const search = new URLSearchParams();
    if (params?.role) search.set("role", params.role);
    if (params?.round_type) search.set("round_type", params.round_type);
    if (params?.modality) search.set("modality", params.modality);
    if (params?.eval_mode) search.set("eval_mode", params.eval_mode);
    if (params?.status) search.set("status", params.status);
    if (params?.date_from) search.set("date_from", params.date_from);
    if (params?.date_to) search.set("date_to", params.date_to);
    if (params?.page) search.set("page", String(params.page));
    if (params?.limit) search.set("limit", String(params.limit));
    const qs = search.toString();
    return apiFetch<SessionListResponse>(`/api/sessions${qs ? `?${qs}` : ""}`);
  },
  get: (id: string) => apiFetch<SessionDetailResponse>(`/api/sessions/${id}`),
  retake: (id: string, payload: RetakeCreatePayload) =>
    apiFetch<SessionCreatedResponse>(`/api/sessions/${id}/retake`, {
      method: "POST",
      body: payload,
    }),
  remove: (id: string) => apiFetch<void>(`/api/sessions/${id}`, { method: "DELETE" }),
  pause: (id: string) =>
    apiFetch<{ status: string }>(`/api/sessions/${id}/pause`, { method: "POST" }),
  resume: (id: string) =>
    apiFetch<ResumeSessionResponse>(`/api/sessions/${id}/resume`, { method: "POST" }),
  retryEvaluation: (id: string) =>
    apiFetch<{ status: string }>(`/api/sessions/${id}/retry-evaluation`, { method: "POST" }),
  startStream: (id: string, handlers: LiveSseHandlers, signal?: AbortSignal) =>
    streamPostSse(`/api/sessions/${id}/start`, undefined, handlers, signal),
  turnStream: (
    id: string,
    formData: FormData,
    handlers: LiveSseHandlers,
    signal?: AbortSignal,
  ) => streamPostSse(`/api/sessions/${id}/turn`, formData, handlers, signal),
};

export const analyticsApi = {
  trends: (params: { eval_mode: EvalMode; role?: string; round_type?: RoundType | "" }) => {
    const search = new URLSearchParams();
    search.set("eval_mode", params.eval_mode);
    if (params.role) search.set("role", params.role);
    if (params.round_type) search.set("round_type", params.round_type);
    return apiFetch<TrendsResponse>(`/api/analytics/trends?${search.toString()}`);
  },
  readiness: (params?: { role?: string }) => {
    const search = new URLSearchParams();
    if (params?.role) search.set("role", params.role);
    const qs = search.toString();
    return apiFetch<ReadinessResponse>(`/api/analytics/readiness${qs ? `?${qs}` : ""}`);
  },
};

export const checklistApi = {
  list: (params?: { role?: string }) => {
    const search = new URLSearchParams();
    if (params?.role) search.set("role", params.role);
    const qs = search.toString();
    return apiFetch<ChecklistItem[]>(`/api/checklist${qs ? `?${qs}` : ""}`);
  },
  update: (id: string, is_completed: boolean) =>
    apiFetch<ChecklistItem>(`/api/checklist/${id}`, {
      method: "PATCH",
      body: { is_completed },
    }),
  remove: (id: string) => apiFetch<void>(`/api/checklist/${id}`, { method: "DELETE" }),
};

export const storiesApi = {
  list: (params?: { tag?: string }) => {
    const search = new URLSearchParams();
    if (params?.tag) search.set("tag", params.tag);
    const qs = search.toString();
    return apiFetch<StoryBankEntry[]>(`/api/stories${qs ? `?${qs}` : ""}`);
  },
  create: (payload: StoryCreatePayload) =>
    apiFetch<StoryBankEntry>("/api/stories", { method: "POST", body: payload }),
  update: (id: string, payload: StoryUpdatePayload) =>
    apiFetch<StoryBankEntry>(`/api/stories/${id}`, { method: "PATCH", body: payload }),
  remove: (id: string) => apiFetch<void>(`/api/stories/${id}`, { method: "DELETE" }),
};

function roleDisplayScore(role: string): number {
  const words = role.split(/\s+/).filter(Boolean);
  let score = 0;
  for (const w of words) {
    if (w.length > 1 && w === w.toUpperCase() && /[A-Z]/.test(w)) score += 2;
    else if (w === w.toLowerCase() && /[a-z]/.test(w)) score += 1;
  }
  return score;
}

export function dedupeRoleOptions(roles: Array<string | null | undefined>): string[] {
  const byLower = new Map<string, string>();
  for (const raw of roles) {
    const trimmed = raw?.trim();
    if (!trimmed) continue;
    const key = trimmed.toLowerCase();
    const existing = byLower.get(key);
    if (!existing || roleDisplayScore(trimmed) < roleDisplayScore(existing)) {
      byLower.set(key, trimmed);
    }
  }
  return Array.from(byLower.values()).sort((a, b) => a.localeCompare(b));
}
