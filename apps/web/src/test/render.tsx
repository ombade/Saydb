import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { vi } from "vitest";

import { routes } from "@/routes";

/** Render the app at `path` with a fresh cache, as a first visit would. */
export function renderAt(path: string) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

/** `text` is sent as it is (server-sent events); `body` as JSON. */
type Reply = { status: number; body?: unknown; text?: string };

/** Stub fetch with replies by "METHOD /path"; records every request. A list of replies is
 * given out in order, and its last one repeats. */
export function stubApi(replies: Record<string, Reply | Reply[]>) {
  const requests: Request[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((input: Request | string, init?: RequestInit) => {
      const request = typeof input === "string" ? new Request(input, init) : input;
      requests.push(request);
      const path = new URL(request.url).pathname.replace(/^\/api/, "");
      const reply = next(replies[`${request.method} ${path}`]) ?? { status: 404, body: notFound(path) };
      const body = reply.text ?? (reply.body === undefined ? null : JSON.stringify(reply.body));
      return Promise.resolve(
        new Response(body, {
          status: reply.status,
          headers: { "content-type": "application/json" },
        }),
      );
    }),
  );
  return requests;
}

function next(reply: Reply | Reply[] | undefined): Reply | undefined {
  if (!Array.isArray(reply)) {
    return reply;
  }
  return reply.length > 1 ? reply.shift() : reply[0];
}

function notFound(path: string) {
  return { error: { code: "not_found", message: `no stub for ${path}`, details: {}, trace_id: null } };
}
