import createClient, { type Middleware } from "openapi-fetch";

import type { components, paths } from "@/api/schema";

/** The body of every API error (LLD 15): a code to branch on and a message to show. */
export interface ErrorBody {
  code: string;
  message: string;
  details: Record<string, unknown>;
  trace_id: string | null;
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly hint: string | null;
  /** The guard rule that refused the query, such as "table". Null for every other error. */
  readonly rule: string | null;
  readonly traceId: string | null;

  constructor(status: number, body: ErrorBody) {
    super(body.message);
    this.name = "ApiError";
    this.status = status;
    this.code = body.code;
    const hint = body.details.hint;
    this.hint = typeof hint === "string" ? hint : null;
    const rule = body.details.rule;
    this.rule = typeof rule === "string" ? rule : null;
    this.traceId = body.trace_id;
  }
}

const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);

// The API refuses a request that changes something without this header (ADR 0005). A cross-site
// form can't set it, which, with the SameSite=Lax cookie, is the CSRF defence.
const csrfHeader: Middleware = {
  onRequest({ request }) {
    if (!SAFE_METHODS.has(request.method)) {
      request.headers.set("x-requested-with", "dbsay");
    }
    return request;
  },
};

/** The typed client. Same origin, so the browser sends the session cookie by itself. */
export function makeApi(origin: string = window.location.origin) {
  const client = createClient<paths>({
    baseUrl: `${origin}/api`,
    // Look fetch up on each call rather than once, so tests can replace it.
    fetch: (request) => globalThis.fetch(request),
  });
  client.use(csrfHeader);
  return client;
}

export const api = makeApi();

/** Return the data of a call, or throw its error as an ApiError. */
export function unwrap<T>(result: { data?: T; error?: unknown; response: Response }): T {
  if (result.error !== undefined || result.data === undefined) {
    throw new ApiError(result.response.status, errorBody(result.error, result.response));
  }
  return result.data;
}

function errorBody(error: unknown, response: Response): ErrorBody {
  if (typeof error === "object" && error !== null && "error" in error) {
    return (error as { error: ErrorBody }).error;
  }
  return {
    code: "unexpected_response",
    message: `the API answered ${response.status} ${response.statusText}`,
    details: {},
    trace_id: null,
  };
}

export type Me = components["schemas"]["Me"];
