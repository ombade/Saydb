import { useQuery } from "@tanstack/react-query";

import { api, unwrap } from "@/api/client";
import { useIsAdmin } from "@/auth/session";
import { ErrorNote } from "@/components/ErrorNote";

/** Today's questions and tokens against the daily limits, and the last 30 days (LLD 13.2). */
export function UsagePage() {
  const admin = useIsAdmin();
  const usage = useQuery({
    queryKey: ["usage"],
    enabled: admin,
    queryFn: async () => unwrap(await api.GET("/v1/usage")),
  });
  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-xl font-semibold">Usage</h1>
      {admin ? null : <p className="text-sm text-muted-foreground">Only admins see usage.</p>}
      {usage.isError ? <ErrorNote error={usage.error} /> : null}
      {usage.data ? (
        <>
          <dl className="grid grid-cols-2 gap-4 md:grid-cols-4">
            <Figure label="Questions today" value={usage.data.today.questions} />
            <Figure label="Questions left today" value={usage.data.questions_left} of={usage.data.daily_questions} />
            <Figure label="Tokens today" value={usage.data.today.tokens} />
            <Figure label="Tokens left today" value={usage.data.tokens_left} of={usage.data.daily_tokens} />
          </dl>
          <p className="text-xs text-muted-foreground">Days run on UTC. Limits are for the whole workspace.</p>
          <table className="w-full text-left text-sm">
            <caption className="mb-2 text-left font-medium">Last 30 days</caption>
            <thead className="text-xs text-muted-foreground">
              <tr>
                <th className="py-1 font-medium">Day</th>
                <th className="py-1 text-right font-medium">Questions</th>
                <th className="py-1 text-right font-medium">Model calls</th>
                <th className="py-1 text-right font-medium">Tokens</th>
              </tr>
            </thead>
            <tbody>
              {usage.data.days.map((day) => (
                <tr key={day.day} className="border-t border-border">
                  <td className="py-1">{day.day}</td>
                  <td className="py-1 text-right tabular-nums">{day.questions.toLocaleString()}</td>
                  <td className="py-1 text-right tabular-nums">{day.llm_calls.toLocaleString()}</td>
                  <td className="py-1 text-right tabular-nums">{day.tokens.toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {usage.data.days.length === 0 ? (
            <p className="text-sm text-muted-foreground">No questions yet.</p>
          ) : null}
        </>
      ) : null}
    </div>
  );
}

function Figure({ label, value, of }: { label: string; value: number; of?: number }) {
  return (
    <div className="rounded-md border border-border bg-card p-3">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="mt-1 text-lg font-semibold tabular-nums">
        {value.toLocaleString()}
        {of === undefined ? null : (
          <span className="text-sm font-normal text-muted-foreground"> of {of.toLocaleString()}</span>
        )}
      </dd>
    </div>
  );
}
