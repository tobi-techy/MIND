import { ApiError, TransportError } from "./errors.js";

export interface RequestOptions {
  method: "GET" | "POST";
  path: string;
  query?: Record<string, string | number | boolean | undefined>;
  body?: Record<string, unknown>;
  timeoutMs: number;
  idempotencyKey?: string;
}

export interface HttpResult {
  status: number;
  body: unknown;
}

export type FetchLike = (input: string, init: RequestInit) => Promise<Response>;

export class Http {
  constructor(
    private readonly apiKey: string,
    private readonly baseUrl: string,
    private readonly fetchImpl: FetchLike,
  ) {
    if (!apiKey.trim()) {
      throw new TransportError("api_key is empty");
    }
  }

  async request(options: RequestOptions): Promise<HttpResult> {
    const url = new URL(this.baseUrl.replace(/\/$/, "") + options.path);
    if (options.query) {
      for (const [key, value] of Object.entries(options.query)) {
        if (value !== undefined) url.searchParams.set(key, String(value));
      }
    }
    const headers = new Headers({
      Authorization: `Bearer ${this.apiKey}`,
      Accept: "application/json",
    });
    const controller = new AbortController();
    const timer = setTimeout(
      () => controller.abort(new DOMException("The operation was aborted due to timeout", "TimeoutError")),
      options.timeoutMs,
    );
    const init: RequestInit = {
      method: options.method,
      headers,
      signal: controller.signal,
    };
    if (options.body !== undefined) {
      headers.set("Content-Type", "application/json");
      init.body = JSON.stringify(options.body);
    }
    if (options.idempotencyKey) {
      headers.set("Idempotency-Key", options.idempotencyKey);
    }
    let response: Response;
    try {
      response = await this.fetchImpl(url.toString(), init);
    } catch (error) {
      if (isTimeout(error)) {
        throw new TransportError("timeout");
      }
      throw new TransportError("upstream_unavailable");
    } finally {
      clearTimeout(timer);
    }
    const raw = await response.text();
    let parsed: unknown = null;
    if (raw) {
      try {
        parsed = JSON.parse(raw);
      } catch {
        throw new TransportError("upstream_unavailable");
      }
    }
    if (response.status >= 400) {
      throw apiError(response.status, parsed);
    }
    return { status: response.status, body: parsed };
  }
}

function apiError(status: number, parsed: unknown): ApiError {
  const payload =
    parsed && typeof parsed === "object" && "error" in parsed
      ? (parsed as { error: unknown }).error
      : parsed;
  if (!payload || typeof payload !== "object") {
    return new ApiError("upstream_unavailable", "request failed", { status });
  }
  const record = payload as { type?: unknown; message?: unknown; field?: unknown };
  const field = typeof record.field === "string" ? record.field : null;
  return new ApiError(
    typeof record.type === "string" ? record.type : "upstream_unavailable",
    typeof record.message === "string" ? record.message : "request failed",
    { field, status },
  );
}

function isTimeout(error: unknown): boolean {
  if (!error || typeof error !== "object") return false;
  const name = "name" in error ? String(error.name) : "";
  return name === "TimeoutError" || name === "AbortError";
}

export function asObject(value: unknown, what: string): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new ApiError("invalid_response", `${what} response is not an object`, { status: 0 });
  }
  return value as Record<string, unknown>;
}
