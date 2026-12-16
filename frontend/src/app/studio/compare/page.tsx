import Link from "next/link";
import { Suspense } from "react";
import { AGENT_NAMES, AGENT_TONE, Badge, Card, Muted, num } from "@/components/ui";
import { apiGet, type Comparison } from "@/lib/api";

function fmt(v: number | null) {
  return v === null ? "—" : num(v, 3);
}

async function CompareView({ searchParams }: { searchParams: Promise<{ base?: string; candidate?: string }> }) {
  const { base, candidate } = await searchParams;
  if (!base || !candidate) {
    return (
      <Muted>
        Pick two runs on the <Link href="/studio" className="text-sky-700 hover:underline">Studio page</Link> to compare them.
      </Muted>
    );
  }
  const cmp = await apiGet<Comparison>(`/api/v1/evals/compare?base=${encodeURIComponent(base)}&candidate=${encodeURIComponent(candidate)}`);
  if (!cmp) return <Muted>One of these runs was not found.</Muted>;
  const changed = cmp.metrics.filter((m) => m.improved !== null);
  return (
    <div className="space-y-5">
      <div className="grid gap-4 md:grid-cols-2">
        {[
          ["Base", cmp.base],
          ["Candidate", cmp.candidate],
        ].map(([label, run]) => {
          const r = run as Comparison["base"];
          return (
            <Card key={label as string} title={label as string}>
              <Link href={`/studio/runs/${r.id}`} className="text-sky-700 hover:underline">{r.name}</Link>
              <p className="text-xs text-slate-500">
                {r.id.slice(0, 8)} · {r.dataset_version} · ${num(r.cost_usd, 4)} · p50 {num(r.latency_p50_ms / 1000, 1)} s
              </p>
            </Card>
          );
        })}
      </div>

      <Card title="Regression gate (candidate against base)">
        {cmp.gate.passed ? (
          <Badge tone="green">passes</Badge>
        ) : (
          <>
            <Badge tone="red">fails</Badge>
            <ul className="mt-2 list-disc pl-5 text-sm text-rose-800">
              {cmp.gate.failures.map((f) => (
                <li key={f}>{f}</li>
              ))}
            </ul>
          </>
        )}
        <p className="mt-2 text-sm text-slate-600">
          Cost change ${num(cmp.cost_delta_usd, 4)} · p50 latency change {num(cmp.latency_p50_delta_ms / 1000, 2)} s ·{" "}
          {changed.length} metrics moved
        </p>
      </Card>

      <Card title={`Cases that flipped (${cmp.flips.length})`}>
        {!cmp.flips.length ? (
          <Muted>No case changed between pass and fail.</Muted>
        ) : (
          <ul className="space-y-1 text-sm">
            {cmp.flips.map((f) => (
              <li key={f.case_key} className="flex flex-wrap items-center gap-2">
                <Link href={`/studio/runs/${cmp.candidate.id}/cases/${encodeURIComponent(f.case_key)}`} className="font-mono text-sky-700 hover:underline">
                  {f.case_key}
                </Link>
                {f.candidate_passed ? <Badge tone="green">now passes</Badge> : <Badge tone="red">now fails</Badge>}
                {f.blamed_agent && <Badge tone={AGENT_TONE[f.blamed_agent] ?? "slate"}>{AGENT_NAMES[f.blamed_agent] ?? f.blamed_agent}</Badge>}
              </li>
            ))}
          </ul>
        )}
      </Card>

      <Card title="Metrics">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="text-xs uppercase text-slate-500">
              <tr>
                <th className="py-2 pr-3">Metric</th>
                <th className="pr-3">Base</th>
                <th className="pr-3">Candidate</th>
                <th>Change</th>
              </tr>
            </thead>
            <tbody>
              {cmp.metrics.map((m) => (
                <tr key={m.metric} className="border-t border-slate-100">
                  <td className="py-1.5 pr-3 font-mono text-xs">{m.metric}</td>
                  <td className="pr-3 tabular-nums">{fmt(m.base)}</td>
                  <td className="pr-3 tabular-nums">{fmt(m.candidate)}</td>
                  <td className={`tabular-nums ${m.improved === true ? "text-emerald-700" : m.improved === false ? "text-rose-700" : "text-slate-400"}`}>
                    {m.delta === null ? "—" : `${m.delta > 0 ? "+" : ""}${num(m.delta, 3)}`}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
}

export default function ComparePage(props: { searchParams: Promise<{ base?: string; candidate?: string }> }) {
  return (
    <div className="space-y-5">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold">Compare runs</h1>
        <Link href="/studio" className="text-sm text-sky-700 hover:underline">← All runs</Link>
      </div>
      <Suspense fallback={<Muted>Loading comparison…</Muted>}>
        <CompareView {...props} />
      </Suspense>
    </div>
  );
}
