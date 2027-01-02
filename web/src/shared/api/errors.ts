export type ApiErrorCode =
  | "unauthorized"
  | "reauth"
  | "csrf"
  | "forbidden"
  | "not_found"
  | "bad_request"
  | "proposal_changed"
  | "index_not_ready"
  | "publication_held"
  | "override_refused"
  | "too_large"
  | "rate_limited"
  | "internal"
  | "network";

export class ApiError extends Error {
  readonly code: ApiErrorCode | string;
  readonly status: number;
  readonly ref: string | null;

  constructor(code: ApiErrorCode | string, message: string, status = 0, ref: string | null = null) {
    super(message);
    this.name = "ApiError";
    this.code = code;
    this.status = status;
    this.ref = ref;
  }
}

interface ErrorBody {
  error?: unknown;
  message?: unknown;
  ref?: unknown;
}

/** Build an ApiError from an `{error, message}` answer body (or anything else). */
export function toApiError(body: unknown, status: number): ApiError {
  const b = (typeof body === "object" && body !== null ? body : {}) as ErrorBody;
  const code = typeof b.error === "string" ? b.error : status >= 500 ? "internal" : "bad_request";
  const message = typeof b.message === "string" ? b.message : `Request failed (${status})`;
  return new ApiError(code, message, status, typeof b.ref === "string" ? b.ref : null);
}

/** The data of an openapi-fetch result, or a thrown ApiError. */
export function unwrap<T>(result: { data?: T; error?: unknown; response: Response }): T {
  if (result.error !== undefined || result.data === undefined) {
    if (result.error === undefined && result.response.ok) return undefined as T;
    throw toApiError(result.error, result.response.status);
  }
  return result.data;
}
