import { ArrowRight, Sparkles } from "lucide-react";
import { type CSSProperties, lazy, type ReactNode, Suspense } from "react";
import { Link } from "react-router";

import { useInfo } from "@/api/info";
import { DemoBanner } from "@/components/DemoBanner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { DATABASES, FEATURES, SAFETY, STEPS } from "@/home/content";
import { LINKS, SIGN_IN } from "@/home/links";
import { SdkSection } from "@/home/SdkSection";
import { WorkedExample } from "@/home/WorkedExample";
import { Mascot } from "@/play/Mascot";
import { SpotlightCard } from "@/play/SpotlightCard";
import { ThemeSwitch } from "@/theme/ThemeSwitch";

// The charts are a large part of the code, so the first screen doesn't wait for them.
const DashboardSample = lazy(async () => ({
  default: (await import("@/home/DashboardSample")).DashboardSample,
}));

/** What someone signed out sees at `/`. Every claim here has to match the root README. */
export function IndexPage() {
  const demo = useInfo().mode === "demo";
  const start = demo ? "Try the demo" : "Sign in with GitHub";
  return (
    <div className="min-h-screen">
      <DemoBanner />
      <TopBar />
      <main className="mx-auto flex max-w-6xl flex-col gap-20 px-4 pt-6 pb-16 sm:px-6 md:gap-28">
        <Opening start={start} />
        <Steps />
        <Features />
        <Dashboards />
        <Safety />
        <Databases />
        <SdkSection />
      </main>
      <Footer />
    </div>
  );
}

function TopBar() {
  const link =
    "hidden rounded-md px-3 py-1.5 text-sm text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring sm:block";
  return (
    <header className="sticky top-0 z-30 border-b border-border bg-background/85 backdrop-blur">
      <div className="mx-auto flex h-14 max-w-6xl items-center gap-1 px-4 sm:px-6">
        <span className="mr-auto flex items-center gap-2 text-lg font-semibold tracking-tight">
          <Mascot className="size-8" />
          dbsay
        </span>
        <nav aria-label="Site" className="flex items-center">
          <a href="#sdk" className={link}>
            SDK
          </a>
          <a href={LINKS.docs} className={link}>
            Docs
          </a>
          <a href={LINKS.github} className={link}>
            GitHub
          </a>
        </nav>
        <ThemeSwitch />
        <Button asChild size="sm" className="ml-1">
          <Link to="/login">Sign in</Link>
        </Button>
      </div>
    </header>
  );
}

function Opening({ start }: { start: string }) {
  return (
    <section className="glow grid items-center gap-10 rounded-3xl border border-border p-6 md:p-12 lg:grid-cols-2">
      <div className="cascade flex min-w-0 flex-col items-start gap-5">
        <Mascot mood="happy" className="size-24 md:size-28" />
        <h1 className="text-4xl font-semibold tracking-tight text-balance md:text-5xl">
          Ask your database. Check the answer.
        </h1>
        <p className="text-lg text-muted-foreground">
          Type a question in plain English. dbsay writes the query, runs it on a login that can only
          read, and shows you both the query and the rows.
        </p>
        <div className="flex flex-wrap gap-3">
          <Button asChild className="group">
            <a href={SIGN_IN}>
              {start}
              <ArrowRight aria-hidden className="transition-transform group-hover:translate-x-0.5" />
            </a>
          </Button>
          <Button asChild variant="secondary">
            <a href="#sdk">Use the SDK</a>
          </Button>
        </div>
        <Badge tone="accent">
          <Sparkles aria-hidden />
          AI included, no key needed
        </Badge>
      </div>
      <WorkedExample />
    </section>
  );
}

function Section({ id, title, text, children }: { id: string; title: string; text: string; children: ReactNode }) {
  return (
    <section aria-labelledby={id} className="flex flex-col gap-8">
      <div className="max-w-2xl">
        <h2 id={id} className="text-3xl font-semibold tracking-tight text-balance">
          {title}
        </h2>
        <p className="mt-3 text-muted-foreground">{text}</p>
      </div>
      {children}
    </section>
  );
}

function Steps() {
  return (
    <Section id="how" title="From question to answer" text="Four steps, and you can look inside each of them.">
      <ol className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {STEPS.map(({ Icon, title, text }, index) => (
          <li key={title} className="rounded-xl border border-border bg-card p-5 text-sm">
            <div className="flex items-center justify-between text-primary">
              <Icon aria-hidden className="size-6" />
              <span aria-hidden className="text-2xl font-semibold opacity-40">
                {index + 1}
              </span>
            </div>
            <h3 className="mt-4 text-base font-semibold">{title}</h3>
            <p className="mt-1 text-muted-foreground">{text}</p>
          </li>
        ))}
      </ol>
    </Section>
  );
}

function Features() {
  return (
    <Section id="features" title="Good company for your data" text="More than a box that writes SQL.">
      <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {FEATURES.map(({ Icon, title, text, hue }) => (
          <li key={title}>
            <SpotlightCard style={{ "--hue": hue } as CSSProperties} className="group h-full p-5">
              <span
                aria-hidden
                className="flex size-11 items-center justify-center rounded-xl bg-[oklch(0.72_0.15_var(--hue)/0.18)] text-[oklch(0.68_0.16_var(--hue))] transition-transform duration-200 group-hover:scale-110 group-hover:-rotate-6"
              >
                <Icon className="size-5" />
              </span>
              <h3 className="mt-4 text-base font-semibold">{title}</h3>
              <p className="mt-1 text-muted-foreground">{text}</p>
            </SpotlightCard>
          </li>
        ))}
      </ul>
    </Section>
  );
}

function Dashboards() {
  return (
    <Section
      id="dashboards"
      title="Dashboards from one sentence"
      text="“Build a dashboard for the CEO with an overview of sales.” It asks at most five questions, shows you the plan, then builds charts you can click, move and change in words. Hover over these two."
    >
      <Suspense fallback={<div className="h-72 animate-pulse rounded-xl bg-muted" />}>
        <DashboardSample />
      </Suspense>
    </Section>
  );
}

function Safety() {
  return (
    <Section id="safety" title="Careful by design" text="It is your database. These limits are in the code, not in a prompt.">
      <ul className="grid gap-x-8 gap-y-6 sm:grid-cols-2 lg:grid-cols-3">
        {SAFETY.map(({ Icon, title, text }) => (
          <li key={title} className="flex gap-3 text-sm">
            <Icon aria-hidden className="mt-0.5 size-5 shrink-0 text-success" />
            <div>
              <h3 className="text-base font-semibold">{title}</h3>
              <p className="mt-1 text-muted-foreground">{text}</p>
            </div>
          </li>
        ))}
      </ul>
    </Section>
  );
}

function Databases() {
  return (
    <Section id="databases" title="Works with what you have" text="Connect one database or several, and switch between them.">
      <ul className="grid gap-4 sm:grid-cols-3">
        {DATABASES.map(({ name, text }) => (
          <li key={name} className="rounded-xl border border-border bg-card p-5 text-sm">
            <h3 className="text-base font-semibold">{name}</h3>
            <p className="mt-1 text-muted-foreground">{text}</p>
          </li>
        ))}
      </ul>
    </Section>
  );
}

function Footer() {
  const links = [
    ["Docs", LINKS.docs],
    ["GitHub", LINKS.github],
    ["Security policy", LINKS.security],
    ["Licence", LINKS.licence],
  ] as const;
  return (
    <footer className="border-t border-border">
      <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-6 gap-y-2 px-4 py-6 text-sm text-muted-foreground sm:px-6">
        <span className="mr-auto">dbsay, Apache-2.0</span>
        {links.map(([name, href]) => (
          <a key={name} href={href} className="underline-offset-4 hover:text-foreground hover:underline">
            {name}
          </a>
        ))}
      </div>
    </footer>
  );
}
