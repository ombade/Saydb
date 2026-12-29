import { expect, test, vi } from "vitest";

import { ApiError } from "@/api/client";
import { Saver } from "@/dashboards/page/saver";
import { contentsOf } from "@/dashboards/page/draft";
import { dashboard } from "@/dashboards/page/testing";
import type { Contents } from "@/dashboards/types";

const start = contentsOf(dashboard());
const titled = (title: string): Contents => ({ ...start, title });

test("saves wait for each other, and each uses the version of the one before", async () => {
  let running = 0;
  const send = vi.fn(async ({ version }: { version: number }) => {
    running += 1;
    expect(running).toBe(1);
    await Promise.resolve();
    running -= 1;
    return { version: version + 1 };
  });
  const saver = new Saver({ contents: start, version: 7 }, send, vi.fn());

  expect(await Promise.all([saver.save(titled("One")), saver.save(titled("Two"))])).toEqual([true, true]);
  expect(send.mock.calls.map(([body]) => body.version)).toEqual([7, 8]);
});

test("after a conflict nothing more is sent until their version is loaded", async () => {
  const error = new ApiError(409, { code: "conflict", message: "changed", details: {}, trace_id: null });
  const send = vi.fn().mockRejectedValueOnce(error).mockResolvedValue({ version: 10 });
  const report = vi.fn();
  const saver = new Saver({ contents: start, version: 1 }, send, report);

  expect(await saver.save(titled("Mine"))).toBe(false);
  expect(await saver.save(titled("Mine again"))).toBe(false);
  expect(send).toHaveBeenCalledTimes(1);
  expect(report).toHaveBeenLastCalledWith(expect.objectContaining({ type: "failed", conflict: true }));

  saver.reset({ contents: start, version: 9 });
  expect(await saver.save(titled("Later"))).toBe(true);
  expect(send).toHaveBeenLastCalledWith(expect.objectContaining({ version: 9 }));
});
