import Link from "next/link";
import { Suspense } from "react";
import { notFound } from "next/navigation";
import { AGENT_NAMES, AGENT_TONE, Badge, Card, Muted, num, pct } from "@/components/ui";
import { apiGet, type EvalCaseDetail } from "@/lib/api";

function Json({ value }: { value: unknown }) {
  return (
    <pre className="max-h-[32rem] overflow-auto rounded bg-slate-50 p-3 font-mono text-xs leading-relaxed text-slate-800">
      {JSON.stringify(value, null, 2)}
    </pre>
  );
}

async function CaseView({ params }: { params: Promise<{ id: string; key: string }> }) {
  const { id, key } = await params;
  const caseKey = decodeURIComponent(key);
  const c = await apiGet<EvalCaseDetail>(`/api/v1/evals/runs/${id}/cases/${encodeURIComponent(caseKey)}`);
  if (!c) notFound();
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="font-mono text-sm text-slate-500">eval run {id.slice(0, 8)}</p>
          <h1 className="font-mono text-2xl font-semibold">{c.case_key}</h1>
          <div className="mt-1 flex flex-wrap items-center gap-2 text-sm">
            {c.passed ? <Badge tone="green">pass</Badge> : <Badge tone="red">fail</Badge>}
            {c.difficulty && <Badge>{c.difficulty}</Badge>}
            {c.blamed_agent && (
              <Badge tone={AGENT_TONE[c.blamed_agent] ?? "slate"}>blamed: {AGENT_NAMES[c.blamed_agent] ?? c.blamed_agent}</Badge>
            )}
            <span className="text-slate-600">{num(c.latency_ms / 1000, 1)} s · ${num(c.cost_usd, 4)}</span>
          </div>
        </div>
        <div className="flex gap-4 text-sm">
          {c.agent_run_id && (
            <Link href={`/runs/${c.agent_run_id}`} className="text-sky-700 hover:underline">Open agent trace and replay →</Link>
          )}
          <Link href={`/studio/runs/${id}`} className="text-sky-700 hover:underline">← Back to run</Link>
        </div>
      </div>

      {(c.failures.length > 0 || c.error) && (
        <Card title="Why it failed">
          <ul className="list-disc space-y-1 pl-5 text-sm text-rose-800">
            {c.error && <li>{c.error}</li>}
            {c.failures.map((f) => (
              <li key={f}>{f}</li>
            ))}
          </ul>
        </Card>
      )}

      <Card title="Scores by stage">
        <div className="grid gap-4 md:grid-cols-3">
          {Object.entries(c.scores).map(([stage, scores]) => (
            <div key={stage}>
              <h3 className="mb-1 font-mono text-xs uppercase text-slate-500">{stage}</h3>
              <dl className="space-y-0.5 text-sm">
                {Object.entries(scores).map(([m, v]) => (
                  <div key={m} className="flex justify-between gap-2">
                    <dt className="font-mono text-xs text-slate-600">{m}</dt>
                    <dd className={v < 1 ? "text-rose-700 tabular-nums" : "tabular-nums"}>{pct(v)}</dd>
                  </div>
                ))}
              </dl>
            </div>
          ))}
        </div>
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Expected (golden label)">
          <Json value={c.expected} />
        </Card>
        <Card title="Actual (agent output)">
          <Json value={c.output} />
        </Card>
      </div>
    </div>
  );
}

export default function EvalCasePage(props: { params: Promise<{ id: string; key: string }> }) {
  return (
    <Suspense fallback={<Muted>Loading case…</Muted>}>
      <CaseView {...props} />
    </Suspense>
  );
}
