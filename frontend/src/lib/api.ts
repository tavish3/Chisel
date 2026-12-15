import type { HealthResponse, LoginRequest, RegisterRequest, User } from "./types";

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
