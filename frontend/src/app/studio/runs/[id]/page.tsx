import Link from "next/link";
import { Suspense } from "react";
import { notFound } from "next/navigation";
import { AGENT_NAMES, AGENT_TONE, Badge, Card, Label, Muted, metric, num, when } from "@/components/ui";
import { apiGet, type EvalCase, type EvalRun } from "@/lib/api";

const AGENT_ORDER = ["overall", "document_intelligence", "investigation", "policy_rag", "action", "critic", "supervisor"];

function MetricValue({ name, value }: { name: string; value: number }) {
  return <span className="tabular-nums">{metric(name, value)}</span>;
}

async function RunDetailView({ params, searchParams }: { params: Promise<{ id: string }>; searchParams: Promise<{ failed?: string }> }) {
  const { id } = await params;
  const { failed } = await searchParams;
  const run = await apiGet<EvalRun>(`/api/v1/evals/runs/${id}`);
  if (!run) notFound();
  const failedOnly = failed === "1";
  const cases = (await apiGet<EvalCase[]>(`/api/v1/evals/runs/${id}/cases${failedOnly ? "?failed_only=true" : ""}`)) ?? [];
  const agents = Object.keys(run.by_agent).sort((a, b) => AGENT_ORDER.indexOf(a) - AGENT_ORDER.indexOf(b));
  const blameCounts: Record<string, number> = {};
  for (const c of cases) if (!c.passed && c.blamed_agent) blameCounts[c.blamed_agent] = (blameCounts[c.blamed_agent] ?? 0) + 1;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="font-mono text-sm text-slate-500">eval run {run.id}</p>
          <h1 className="text-2xl font-semibold">{run.name}</h1>
          <div className="mt-1 flex flex-wrap items-center gap-2 text-sm text-slate-600">
            <Label value={run.status} />
            <span>
              dataset {run.dataset_version} · ${num(run.cost_usd, 4)} · p50 {num(run.latency_p50_ms / 1000, 1)} s · p95{" "}
              {num(run.latency_p95_ms / 1000, 1)} s · started {when(run.started_at)}
              {run.git_commit ? ` · commit ${run.git_commit.slice(0, 7)}` : ""}
            </span>
          </div>
          {run.status === "running" && (
            <p className="mt-1 text-sm text-slate-500">
              Running: {run.progress.done ?? 0} of {run.progress.total ?? "?"} cases. Reload to update.
            </p>
          )}
          {run.error && <p className="mt-1 text-sm text-rose-700">{run.error}</p>}
        </div>
        <Link href="/studio" className="text-sm text-sky-700 hover:underline">← All runs</Link>
      </div>

      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {agents.map((agent) => (
          <Card
            key={agent}
            title={<Badge tone={AGENT_TONE[agent] ?? "slate"}>{AGENT_NAMES[agent] ?? agent}</Badge>}
            right={blameCounts[agent] ? <span className="text-xs text-rose-700">{blameCounts[agent]} failures blamed</span> : null}
          >
            <dl className="space-y-1 text-sm">
              {Object.entries(run.by_agent[agent]).map(([metric, value]) => (
                <div key={metric} className="flex justify-between gap-3">
                  <dt className="font-mono text-xs text-slate-600">{metric}</dt>
                  <dd><MetricValue name={metric} value={value} /></dd>
                </div>
              ))}
            </dl>
          </Card>
        ))}
      </div>

      <Card
        title={`Cases (${cases.length})`}
        right={
          <Link href={failedOnly ? `/studio/runs/${id}` : `/studio/runs/${id}?failed=1`} className="text-sm text-sky-700 hover:underline">
            {failedOnly ? "Show all" : "Failed only"}
          </Link>
        }
      >
        {!cases.length ? (
          <Muted>{failedOnly ? "No failed cases." : "No case results yet."}</Muted>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs uppercase text-slate-500">
                <tr>
                  <th className="py-2 pr-3">Case</th>
                  <th className="pr-3">Difficulty</th>
                  <th className="pr-3">Result</th>
                  <th className="pr-3">Blamed agent</th>
                  <th className="pr-3">Failures</th>
                  <th className="pr-3">Latency</th>
                  <th>Trace</th>
                </tr>
              </thead>
              <tbody>
                {cases.map((c) => (
                  <tr key={c.id} className="border-t border-slate-100 align-top">
                    <td className="py-2 pr-3">
                      <Link href={`/studio/runs/${id}/cases/${encodeURIComponent(c.case_key)}`} className="font-mono text-sky-700 hover:underline">
                        {c.case_key}
                      </Link>
                    </td>
                    <td className="pr-3">{c.difficulty ?? "—"}</td>
                    <td className="pr-3">{c.passed ? <Badge tone="green">pass</Badge> : <Badge tone="red">fail</Badge>}</td>
                    <td className="pr-3">
                      {c.blamed_agent ? <Badge tone={AGENT_TONE[c.blamed_agent] ?? "slate"}>{AGENT_NAMES[c.blamed_agent] ?? c.blamed_agent}</Badge> : "—"}
                    </td>
                    <td className="pr-3 text-xs text-slate-600">{c.error ?? (c.failures.join("; ") || "—")}</td>
                    <td className="pr-3 tabular-nums">{num(c.latency_ms / 1000, 1)} s</td>
                    <td>
                      {c.agent_run_id ? (
                        <Link href={`/runs/${c.agent_run_id}`} className="text-sky-700 hover:underline">open</Link>
                      ) : (
                        "—"
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}

export default function EvalRunPage(props: { params: Promise<{ id: string }>; searchParams: Promise<{ failed?: string }> }) {
  return (
    <Suspense fallback={<Muted>Loading run…</Muted>}>
      <RunDetailView {...props} />
    </Suspense>
  );
}
