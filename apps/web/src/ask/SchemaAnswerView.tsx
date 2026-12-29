import { useMemo } from "react";
import { useNavigate } from "react-router";

import type { SchemaAnswer } from "@/ask/stream";
import { Button } from "@/components/ui/button";
import { useSchema } from "@/connections/knowledge";
import { Diagram } from "@/schema/Diagram";
import { linksBetween } from "@/schema/graph";

/** An answer about the tables: the text, the tables drawn with their links, and what to ask
 * next. The drawing comes from the stored schema, not from the model. */
export function SchemaAnswerView({
  answer,
  connectionId,
  onAsk,
}: {
  answer: SchemaAnswer;
  connectionId: string;
  onAsk: (question: string) => void;
}) {
  const navigate = useNavigate();
  const schema = useSchema(connectionId, answer.tables.length > 0).data;
  const [tables, links] = useMemo(() => {
    const named = new Set(answer.tables);
    const found = schema?.tables.filter(({ ref }) => named.has(ref)) ?? [];
    return [found, linksBetween(found, schema?.relationships ?? [])];
  }, [answer.tables, schema]);
  return (
    <div className="flex flex-col gap-4">
      <div className="flex max-w-prose flex-col gap-3 leading-relaxed">
        {answer.text.split(/\n\s*\n/).map((paragraph) => (
          <p key={paragraph} className="whitespace-pre-line">
            {paragraph}
          </p>
        ))}
      </div>
      {tables.length > 0 ? (
        <Diagram
          small
          tables={tables}
          links={links}
          current={null}
          name="database"
          onOpen={(ref) => {
            void navigate(`/c/${connectionId}/schema?table=${encodeURIComponent(ref)}`);
          }}
        />
      ) : null}
      {answer.follow_ups.length > 0 ? (
        <div className="flex flex-wrap gap-2">
          {answer.follow_ups.map((question) => (
            <Button
              key={question}
              variant="secondary"
              size="sm"
              className="h-auto py-1.5 text-left whitespace-normal"
              onClick={() => {
                onAsk(question);
              }}
            >
              {question}
            </Button>
          ))}
        </div>
      ) : null}
    </div>
  );
}
