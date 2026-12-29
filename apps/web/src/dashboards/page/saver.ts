import { ApiError } from "@/api/client";
import type { Contents, Dashboard } from "@/dashboards/types";
import type { DraftAction } from "@/dashboards/page/draft";

type Send = (body: Contents & { version: number }) => Promise<Pick<Dashboard, "version">>;

/** Writes contents one save at a time, each on top of the version the one before it got. It
 * lives outside React's state so that the last save can still finish after the page is left. */
export class Saver {
  private queue: Promise<void> = Promise.resolve();
  private stored: Contents;
  private version: number;
  private stopped = false;
  private readonly send: Send;
  private readonly report: (action: DraftAction) => void;

  constructor(
    start: { contents: Contents; version: number },
    send: Send,
    report: (action: DraftAction) => void,
  ) {
    this.stored = start.contents;
    this.version = start.version;
    this.send = send;
    this.report = report;
  }

  /** Resolves when these contents are stored, or with false if they couldn't be. */
  async save(contents: Contents): Promise<boolean> {
    const mine = this.queue.then(() => this.write(contents));
    this.queue = mine;
    await mine;
    return this.stored === contents;
  }

  /** Starts again from what the server has. */
  reset(start: { contents: Contents; version: number }): void {
    this.stored = start.contents;
    this.version = start.version;
    this.stopped = false;
  }

  /** Nothing is written any more, not even on leaving. For a dashboard that is gone. */
  stop(): void {
    this.stopped = true;
  }

  private async write(contents: Contents): Promise<void> {
    if (this.stopped || contents === this.stored) {
      return;
    }
    this.report({ type: "saving" });
    try {
      const { version } = await this.send({ ...contents, version: this.version });
      this.stored = contents;
      this.version = version;
      this.report({ type: "saved", contents, version });
    } catch (cause) {
      const error = cause instanceof Error ? cause : new Error("The dashboard wasn't saved.");
      const conflict = error instanceof ApiError && error.code === "conflict";
      this.stopped = conflict;
      this.report({ type: "failed", error, contents, conflict });
    }
  }
}
