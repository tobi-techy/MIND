/** Errors the client raises. record hides transport failures unless strict is true. */

export class PriorError extends Error {
  constructor(message: string) {
    super(message);
    this.name = new.target.name;
  }
}

export class PriorValidationError extends PriorError {
  constructor(message: string) {
    super(message);
  }
}

export class RecordError extends PriorError {
  constructor(message: string, options?: { cause?: unknown }) {
    super(message);
    if (options && "cause" in options) {
      this.cause = options.cause;
    }
  }
}

export class TransportError extends PriorError {
  constructor(message = "upstream_unavailable") {
    super(message);
  }
}

/** The method names a route this API does not serve. The client does not invent a result. */
export class RouteUnavailable extends PriorError {
  readonly method: string;
  readonly route: string;
  readonly errorType = "route_unavailable";

  constructor(method: string, route: string) {
    super(`route_unavailable: ${method} ${route} is not served`);
    this.method = method;
    this.route = route;
  }
}

export class ApiError extends PriorError {
  readonly errorType: string;
  readonly field: string | null;
  readonly status: number;

  constructor(
    errorType: string,
    message: string,
    options: { field?: string | null; status?: number } = {},
  ) {
    super(`${errorType}: ${message}`);
    this.errorType = errorType;
    this.field = options.field ?? null;
    this.status = options.status ?? 0;
  }
}

const PERMANENT = new Set([
  "time_order_violation",
  "conflict",
  "lineage_violation",
  "invalid_request",
  "not_found",
  "forbidden_scope",
  "unauthorized",
  "route_unavailable",
]);

export function retryable(error: unknown): boolean {
  if (error instanceof PriorValidationError || error instanceof RouteUnavailable) {
    return false;
  }
  if (error instanceof ApiError) {
    if (PERMANENT.has(error.errorType)) return false;
    if (error.status && error.status < 500 && error.status !== 429) return false;
    return true;
  }
  if (error instanceof TransportError) return true;
  return false;
}

export function publicError(error: unknown): string {
  if (error instanceof PriorError) return error.message;
  if (error instanceof Error) return error.name;
  return "Error";
}
