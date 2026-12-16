import Link from "next/link";
import { Suspense } from "react";
import { notFound } from "next/navigation";
import { replayRun } from "@/app/actions";
import { RecommendationCard, TraceStrip } from "@/components/case-parts";
import { ReplayForm } from "@/components/forms";
import { AGENT_NAMES, AGENT_TONE, Badge, Card, Label, Muted, NODE_AGENT, num, when } from "@/components/ui";
import { apiGet, type RunDetail } from "@/lib/api";

type State = {
  analytics?: { question: string; sql: string; rows: unknown[]; error: string | null; finding: string | null }[];
  critiques?: { verdict: string; attempt: number; issues: { check: string; severity: string; message: string }[]; repaired: string[] }[];
};

async function RunView({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const run = await apiGet<RunDetail>(`/api/v1/runs/${id}`);
  if (!run) notFound();
  const last = run.trace.at(-1);
  const nodes = (await apiGet<{ nodes: string[] }>(`/api/v1/agents`))?.nodes ?? [];
  const state = last ? ((await apiGet<{ state: State }>(`/api/v1/runs/${id}/state/${last.step}`))?.state ?? {}) : {};
  const usage = (run.config.usage_by_stage ?? {}) as Record<string, { calls: number; input_tokens: number; output_tokens: number; cost_usd: number }>;
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="font-mono text-sm text-slate-500">run {run.id}</p>
          <h1 className="text-2xl font-semibold">Agent trace</h1>
          <div className="mt-1 flex flex-wrap gap-2 text-sm text-slate-600">
            <Label value={run.status} />
            <span>
              {run.steps} steps · {num(run.latency_ms / 1000, 1)} s · {run.input_tokens + run.output_tokens} tokens · ${num(run.cost_usd, 4)}
            </span>
            {run.replay_of_id && (
              <span>
                · replay of{" "}
                <Link className="text-sky-700 hover:underline" href={`/runs/${run.replay_of_id}`}>
                  {run.replay_of_id.slice(0, 8)}
                </Link>{" "}
                from {run.replay_from_node}
              </span>
            )}
          </div>
        </div>
        <Link href={`/cases/${run.case_id}`} className="text-sm text-sky-700 hover:underline">
          ← Back to case
        </Link>
      </div>

      {(run.status === "queued" || run.status === "running") && (
        <p className="rounded border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">
          {run.status === "queued" ? "Queued for the background worker." : "The agents are working on this case."} Reload
          the page in a few seconds to see the result.
        </p>
      )}
      {run.error && <p className="rounded border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-800">{run.error}</p>}

      <Card title="Path through the agents">
        <TraceStrip nodes={run.trace.map((t) => t.node)} />
        <ol className="mt-4 space-y-1 text-sm">
          {run.trace.map((t) => {
            const agent = NODE_AGENT[t.node] ?? "supervisor";
            return (
              <li key={t.step} className="flex items-center gap-3">
                <span className="w-6 text-right text-slate-400">{t.step}</span>
                <Badge tone={AGENT_TONE[agent] ?? "slate"}>{AGENT_NAMES[agent]}</Badge>
                <span className="font-mono">{t.node}</span>
                <span className="text-xs text-slate-400">{when(t.created_at)}</span>
                {t.errors.length > 0 && <span className="text-xs text-red-700">{t.errors.at(-1)}</span>}
              </li>
            );
          })}
        </ol>
      </Card>

      <RecommendationCard run={run} />

      <div className="grid gap-5 lg:grid-cols-2">
        <Card title="Investigation & Analytics: read-only SQL">
          {(state.analytics ?? []).length === 0 ? (
            <Muted>No queries.</Muted>
          ) : (
            <ul className="space-y-3 text-sm">
              {state.analytics!.map((q, i) => (
                <li key={i}>
                  <p className="text-slate-700">{q.question}</p>
                  <pre className="mt-1 overflow-x-auto rounded bg-slate-900 p-2 text-xs text-slate-100">{q.sql}</pre>
                  {q.error ? <p className="text-xs text-red-700">{q.error}</p> : <p className="text-xs text-slate-600">→ {q.finding}</p>}
                </li>
              ))}
            </ul>
          )}
        </Card>
        <Card title="Evaluator & Critic: every attempt">
          {(state.critiques ?? []).length === 0 ? (
            <Muted>The critic has not run.</Muted>
          ) : (
            <ul className="space-y-3 text-sm">
              {state.critiques!.map((c) => (
                <li key={c.attempt}>
                  <div className="flex items-center gap-2">
                    <span className="text-slate-500">Attempt {c.attempt}</span>
                    <Label value={c.verdict} />
                  </div>
                  <ul className="mt-1 space-y-0.5">
                    {c.issues.map((i, k) => (
                      <li key={k}>
                        <span className="text-slate-500">[{i.check}]</span> {i.message}
                      </li>
                    ))}
                    {c.repaired.map((r, k) => (
                      <li key={`r${k}`} className="text-amber-800">
                        repaired: {r}
                      </li>
                    ))}
                  </ul>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>

      <Card title={`Tool calls (${run.tool_calls.length})`}>
        <table className="w-full text-left text-xs">
          <thead className="text-slate-500">
            <tr>
              <th className="py-1">Step</th>
              <th>Tool</th>
              <th>Kind</th>
              <th>Status</th>
              <th>Latency</th>
              <th>Arguments</th>
            </tr>
          </thead>
          <tbody>
            {run.tool_calls.map((t) => (
              <tr key={t.id} className="border-t border-slate-100 align-top">
                <td className="py-1">{t.step}</td>
                <td className="font-mono">{t.tool_name}</td>
                <td>{t.kind}</td>
                <td>
                  <Label value={t.status === "ok" ? "completed" : t.status} />
                </td>
                <td>{num(t.latency_ms, 0)} ms</td>
                <td className="max-w-md truncate font-mono text-slate-500">{JSON.stringify(t.arguments)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>

      {Object.keys(usage).length > 0 && (
        <Card title="Model usage by stage">
          <table className="text-sm">
            <tbody>
              {Object.entries(usage).map(([stage, u]) => (
                <tr key={stage}>
                  <td className="pr-6 text-slate-500">{stage}</td>
                  <td className="pr-6">{u.calls} calls</td>
                  <td className="pr-6">{u.input_tokens + u.output_tokens} tokens</td>
                  <td>${num(u.cost_usd, 4)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}

      <Card title="Replay from any step with a different method or model">
        <ReplayForm action={replayRun.bind(null, run.id)} nodes={nodes.filter((n) => n !== "await_review")} />
        <p className="mt-2 text-xs text-slate-500">Earlier steps are reused from their checkpoint, so only the replayed agents run again.</p>
      </Card>
    </div>
  );
}

export default function RunPage({ params }: { params: Promise<{ id: string }> }) {
  return (
    <Suspense fallback={<p className="text-sm text-slate-500">Loading run…</p>}>
      <RunView params={params} />
    </Suspense>
  );
}
