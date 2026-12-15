import Link from "next/link";
import { Suspense } from "react";
import { startEval } from "@/app/actions";
import { EvalStartForm } from "@/components/forms";
import { Card, Label, Muted, metric, num, when } from "@/components/ui";
import { apiGet, type EvalConfig, type EvalRun } from "@/lib/api";

const HEADLINE = ["cases.pass_rate", "decision.accuracy", "discrepancy.recall", "retrieval.recall_at_5", "tool_use.forbidden_calls"];

async function Configs() {
  const configs = (await apiGet<EvalConfig[]>(`/api/v1/evals/configs`)) ?? [];
  return (
    <Card title="Start a run">
      <EvalStartForm action={startEval} configs={configs} />
      <ul className="mt-3 space-y-1 text-sm text-slate-600">
        {configs.map((c) => (
          <li key={c.key}>
            <span className="font-mono">{c.key}</span>: {c.description}
          </li>
        ))}
      </ul>
    </Card>
  );
}

async function Runs() {
  const runs = (await apiGet<EvalRun[]>(`/api/v1/evals/runs`)) ?? [];
  if (!runs.length) {
    return (
      <Card title="Runs">
        <Muted>No runs yet. Start one above, or run <code className="font-mono">make eval</code>.</Muted>
      </Card>
    );
  }
  return (
    <Card title="Runs">
      <form action="/studio/compare" className="mb-4 flex flex-wrap items-center gap-2 text-sm">
        <span>Compare</span>
        <select name="base" className="rounded border border-slate-300 px-2 py-1">
          {runs.map((r) => (
            <option key={r.id} value={r.id}>{r.name} · {r.id.slice(0, 8)}</option>
          ))}
        </select>
        <span>with</span>
        <select name="candidate" defaultValue={runs[0].id} className="rounded border border-slate-300 px-2 py-1">
          {runs.map((r) => (
            <option key={r.id} value={r.id}>{r.name} · {r.id.slice(0, 8)}</option>
          ))}
        </select>
        <button className="rounded bg-slate-900 px-3 py-1.5 text-white">Compare</button>
      </form>
      <div className="overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead className="text-xs uppercase text-slate-500">
            <tr>
              <th className="py-2 pr-3">Run</th>
              <th className="pr-3">Status</th>
              {HEADLINE.map((m) => (
                <th key={m} className="pr-3 font-mono normal-case">{m}</th>
              ))}
              <th className="pr-3">Cost</th>
              <th className="pr-3">p50</th>
              <th>Started</th>
            </tr>
          </thead>
          <tbody>
            {runs.map((r) => (
              <tr key={r.id} className="border-t border-slate-100">
                <td className="py-2 pr-3">
                  <Link href={`/studio/runs/${r.id}`} className="text-sky-700 hover:underline">{r.name}</Link>
                  <div className="font-mono text-xs text-slate-400">{r.id.slice(0, 8)} · {r.dataset_version}</div>
                </td>
                <td className="pr-3">
                  <Label value={r.status} />
                  {r.status === "running" && r.progress.total ? (
                    <span className="ml-1 text-xs text-slate-500">{r.progress.done ?? 0}/{r.progress.total}</span>
                  ) : null}
                </td>
                {HEADLINE.map((m) => (
                  <td key={m} className="pr-3 tabular-nums">{metric(m, r.metrics[m])}</td>
                ))}
                <td className="pr-3 tabular-nums">${num(r.cost_usd, 4)}</td>
                <td className="pr-3 tabular-nums">{num(r.latency_p50_ms / 1000, 1)} s</td>
                <td className="text-xs text-slate-500">{when(r.started_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

export default function StudioPage() {
  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-2xl font-semibold">Evaluation Studio</h1>
        <p className="mt-1 max-w-3xl text-slate-600">
          Run the golden dataset through the five agents with any model configuration, see which agent
          caused each failure, compare runs side by side and replay a failing case from any step.
        </p>
      </div>
      <Suspense fallback={<Card title="Start a run"><Muted>Loading configurations…</Muted></Card>}>
        <Configs />
      </Suspense>
      <Suspense fallback={<Card title="Runs"><Muted>Loading runs…</Muted></Card>}>
        <Runs />
      </Suspense>
    </div>
  );
}
