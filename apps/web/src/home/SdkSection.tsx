import { useState } from "react";

import { Button } from "@/components/ui/button";
import { CopyButton } from "@/components/ui/copy-button";
import { LINKS } from "@/home/links";
import { cn } from "@/lib/utils";

const INSTALL = 'pip install "dbsay[cli]"';

// The same as in the root README.
const CODE = {
  Python: `from dbsay import DbSay

with DbSay.connect() as db:
    db.ingest()  # reads the schema once
    answer = db.ask("How many films are in each category?")
    print(answer.sql)
    for row in answer.rows:
        print(row)`,
  Shell: `export DBSAY_LLM__API_KEY=...
dbsay init
dbsay ingest
dbsay ask "How many films are in each category?"`,
} as const;

type Language = keyof typeof CODE;
const LANGUAGES: Language[] = ["Python", "Shell"];

export function SdkSection() {
  const [language, setLanguage] = useState<Language>("Python");
  return (
    <section
      id="sdk"
      aria-labelledby="sdk-title"
      className="glow scroll-mt-20 rounded-3xl border border-border p-6 md:p-12"
    >
      <div className="grid items-start gap-8 lg:grid-cols-2">
        <div>
          <h2 id="sdk-title" className="text-3xl font-semibold tracking-tight">
            Or build with the Python SDK
          </h2>
          <p className="mt-3 text-muted-foreground">
            The same pipeline and the same guard, in your own code or in the shell. Open source under
            Apache-2.0. You bring your own model: any with an OpenAI-compatible chat API.
          </p>
          <div className="mt-6 flex items-center justify-between gap-2 rounded-xl border border-border bg-card py-1.5 pr-1.5 pl-4">
            <code className="overflow-x-auto text-sm whitespace-nowrap">{INSTALL}</code>
            <CopyButton text={INSTALL} label="Copy the install command" />
          </div>
          <p className="mt-3 text-sm text-muted-foreground">
            0.1.0 is an alpha and needs Python 3.12 or later. It reads PostgreSQL and MySQL; MongoDB
            comes with the next release.
          </p>
          <div className="mt-6 flex flex-wrap gap-3">
            <Button asChild>
              <a href={LINKS.quickstart}>Read the quickstart</a>
            </Button>
            <Button asChild variant="secondary">
              <a href={LINKS.github}>See it on GitHub</a>
            </Button>
          </div>
        </div>
        <div className="min-w-0 overflow-hidden rounded-2xl border border-border bg-card shadow-xl shadow-black/10">
          <div className="flex items-center gap-1 border-b border-border p-2">
            <div role="group" aria-label="Language" className="flex gap-1">
              {LANGUAGES.map((name) => (
                <button
                  key={name}
                  type="button"
                  aria-pressed={name === language}
                  onClick={() => {
                    setLanguage(name);
                  }}
                  className={cn(
                    "rounded-md px-3 py-1 text-sm outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring",
                    name === language
                      ? "bg-primary/10 font-medium text-primary"
                      : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  {name}
                </button>
              ))}
            </div>
            <CopyButton text={CODE[language]} label="Copy the code" className="ml-auto" />
          </div>
          {/* Focusable, because it scrolls sideways on a phone. */}
          <pre tabIndex={0} className="min-h-56 overflow-x-auto p-4 font-mono text-xs leading-relaxed">
            <code>{CODE[language]}</code>
          </pre>
        </div>
      </div>
    </section>
  );
}
