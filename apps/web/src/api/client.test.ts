import { expect, test } from "vitest";

import { ApiError, unwrap } from "@/api/client";
import { githubIdFor } from "@/pages/LoginPage";

test("unwrap turns an error body into an ApiError with its code and hint", () => {
  const body = {
    error: {
      code: "budget_exceeded",
      message: "this workspace has used its questions for today",
      details: { hint: "The budget resets at midnight UTC." },
      trace_id: null,
    },
  };

  const call = () => unwrap({ error: body, response: new Response(null, { status: 429 }) });

  expect(call).toThrow(ApiError);
  try {
    call();
  } catch (error) {
    const apiError = error as ApiError;
    expect(apiError.status).toBe(429);
    expect(apiError.code).toBe("budget_exceeded");
    expect(apiError.hint).toBe("The budget resets at midnight UTC.");
  }
});

test("unwrap names the status when the body isn't an API error", () => {
  const response = new Response("<html>", { status: 502, statusText: "Bad Gateway" });

  expect(() => unwrap({ error: "<html>", response })).toThrow("the API answered 502 Bad Gateway");
});

test("a test login name always maps to the same GitHub id", () => {
  expect(githubIdFor("local-admin")).toBe(githubIdFor("local-admin"));
  expect(githubIdFor("local-admin")).not.toBe(githubIdFor("local-analyst"));
});
