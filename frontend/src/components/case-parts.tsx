import Link from "next/link";
import { decideAction, editAction } from "@/app/actions";
import { ActionControls } from "@/components/forms";
import { AGENT_NAMES, AGENT_TONE, Badge, Card, Label, Muted, NODE_AGENT, num, when } from "@/components/ui";
import { apiGet, publicUrl, type Action, type AuditEvent, type DocumentInfo, type Note, type Passage, type Recommendation, type Run } from "@/lib/api";

export function RecommendationCard({ run }: { run: Run }) {
  const rec = run.recommendation;
  if (!rec) {
    return (
      <Card title="Recommendation">
        <Muted>The last run ({run.status}) produced no recommendation. {run.error}</Muted>
      </Card>
    );
  }
  return (
    <Card
      title="Agents' recommendation"
      right={
        <Link href={`/runs/${run.id}`} className="text-sm text-sky-700 hover:underline">
          Agent trace and replay →
        </Link>
      }
    >
      <div className="flex flex-wrap items-center gap-3">
        <span className="text-sm text-slate-500">Decision</span>
        <Label value={rec.decision} />
        <span className="text-sm text-slate-500">Risk</span>
        <Label value={rec.risk_rating} />
        <span className="text-sm text-slate-500">Confidence</span>
        <span className="text-sm font-medium">{num(rec.confidence, 2)}</span>
        <span className="text-sm text-slate-500">Critic</span>
        <Label value={rec.critic_verdict} />
      </div>
      <p className="mt-3 text-[15px] leading-relaxed text-slate-800">{rec.summary}</p>
      {rec.guardrails_applied.length > 0 && (
        <div className="mt-3 rounded border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
          <p className="font-medium">Guardrails applied</p>
          <ul className="mt-1 list-disc pl-5">
            {rec.guardrails_applied.map((g, i) => (
              <li key={i}>{g}</li>
            ))}
          </ul>
        </div>
      )}
      {rec.critic_issues.length > 0 && (
        <div className="mt-3 text-sm">
          <p className="font-medium text-slate-700">What the critic checked and found</p>
          <ul className="mt-1 space-y-1">
            {rec.critic_issues.map((i, k) => (
              <li key={k} className="flex gap-2">
                <Label value={i.severity} />
                <span className="text-slate-500">{i.check}</span>
                <span>{i.message}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
      {rec.policy_not_found.length > 0 && <p className="mt-3 text-sm text-slate-500">No policy found for: {rec.policy_not_found.join("; ")}</p>}
    </Card>
  );
}

export function Findings({ rec }: { rec: Recommendation }) {
  return (
    <Card title={`Findings (${rec.discrepancies.length})`}>
      {rec.discrepancies.length === 0 ? (
        <Muted>Everything matches across the application, documents, CRM and case history.</Muted>
      ) : (
        <table className="w-full text-left text-sm">
          <tbody>
            {rec.discrepancies.map((d) => (
              <tr key={d.field} className="border-t border-slate-100 align-top first:border-0">
                <td className="py-2 pr-3">
                  <Label value={d.severity} />
                </td>
                <td className="py-2 pr-3 font-mono text-xs">{d.field}</td>
                <td className="py-2">
                  {d.explanation}
                  {Object.keys(d.values).length > 0 && (
                    <div className="mt-1 font-mono text-xs text-slate-500">
                      {Object.entries(d.values)
                        .map(([k, v]) => `${k}: ${typeof v === "string" ? v : JSON.stringify(v)}`)
                        .join(" · ")}
                    </div>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}

export async function Citations({ rec }: { rec: Recommendation }) {
  const passages = await Promise.all(rec.citations.map((c) => apiGet<Passage>(`/api/v1/policies/citations/${encodeURIComponent(c.citation)}`)));
  return (
    <Card title="Policy cited">
      {rec.citations.length === 0 ? (
        <Muted>No policy cited.</Muted>
      ) : (
        <ul className="space-y-2">
          {rec.citations.map((c, i) => (
            <li key={c.citation}>
              <details className="rounded border border-slate-200 p-2">
                <summary className="cursor-pointer text-sm">
                  <span className="font-mono text-sky-700">{c.citation}</span> <span className="text-slate-700">{c.claim}</span>
                </summary>
                <div className="mt-2 border-l-2 border-sky-200 pl-3 text-sm text-slate-700">
                  <p className="text-xs text-slate-500">{passages[i]?.heading_path}</p>
                  <p className="mt-1 whitespace-pre-line">{passages[i]?.text ?? "Passage unavailable."}</p>
                </div>
              </details>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

export function Actions({ actions }: { actions: Action[] }) {
  return (
    <Card title="Proposed actions (nothing runs until approved)">
      {actions.length === 0 ? (
        <Muted>No actions yet.</Muted>
      ) : (
        <ul className="space-y-3">
          {actions.map((a) => (
            <li key={a.id} className="rounded border border-slate-200 p-3">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-mono text-sm font-medium">{a.tool_name}</span>
                <Label value={a.status} />
                <Badge tone={a.risk_level === "high" ? "red" : a.risk_level === "medium" ? "amber" : "slate"}>{a.risk_level} risk</Badge>
                <span className="text-xs text-slate-500">
                  approvals {a.approvals.length}/{a.approvals_required}
                  {a.approvals_required > 1 ? " (four-eyes)" : ""}
                </span>
              </div>
              {a.rationale && <p className="mt-1 text-sm text-slate-600">{a.rationale}</p>}
              <pre className="mt-2 overflow-x-auto rounded bg-slate-50 p-2 text-xs">{JSON.stringify(a.edited_arguments ?? a.arguments, null, 2)}</pre>
              {a.decision_reason && <p className="mt-1 text-xs text-slate-500">Reason: {a.decision_reason}</p>}
              {a.result && <p className="mt-1 text-xs text-slate-500">Result: {JSON.stringify(a.result).slice(0, 300)}</p>}
              {a.status === "proposed" && (
                <ActionControls
                  approve={decideAction.bind(null, a.id, "approve")}
                  reject={decideAction.bind(null, a.id, "reject")}
                  escalate={decideAction.bind(null, a.id, "escalate")}
                  edit={editAction.bind(null, a.id)}
                  args={a.edited_arguments ?? a.arguments}
                />
              )}
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

export function Documents({ docs }: { docs: DocumentInfo[] }) {
  return (
    <Card title={`Documents (${docs.length})`}>
      {docs.length === 0 ? (
        <Muted>No documents uploaded.</Muted>
      ) : (
        <ul className="space-y-3">
          {docs.map((d) => {
            const failed = d.validation.filter((v) => !v.passed);
            return (
              <li key={d.id} className="rounded border border-slate-200 p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <a href={publicUrl(d.url)} target="_blank" rel="noreferrer" className="font-medium text-sky-700 hover:underline">
                    {d.filename}
                  </a>
                  <Badge tone="blue">{d.doc_type?.replaceAll("_", " ") ?? "unknown"}</Badge>
                  <span className="text-xs text-slate-500">
                    {d.method} · confidence {num(d.classification_confidence, 2)}
                  </span>
                </div>
                <dl className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1 text-sm sm:grid-cols-3">
                  {Object.entries(d.fields)
                    .filter(([k]) => k !== "mrz")
                    .map(([k, f]) => (
                      <div key={k}>
                        <dt className="text-xs text-slate-500">{k.replaceAll("_", " ")}</dt>
                        <dd className="truncate">{f.value === null || f.value === undefined ? "-" : String(f.value)}</dd>
                      </div>
                    ))}
                </dl>
                {failed.length > 0 && (
                  <ul className="mt-2 text-sm text-red-700">
                    {failed.map((v, i) => (
                      <li key={i}>✗ {v.message}</li>
                    ))}
                  </ul>
                )}
                {d.warnings.map((w, i) => (
                  <p key={i} className="mt-1 text-sm text-amber-800">
                    ⚠ {w}
                  </p>
                ))}
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}

export function Notes({ notes }: { notes: Note[] }) {
  if (notes.length === 0) return null;
  return (
    <Card title="Case notes">
      <ul className="space-y-2 text-sm">
        {notes.map((n) => (
          <li key={n.id}>
            <p className="text-xs text-slate-500">
              {n.author} · {when(n.created_at)}
            </p>
            <p className="whitespace-pre-line">{n.body}</p>
          </li>
        ))}
      </ul>
    </Card>
  );
}

export function AuditTimeline({ events }: { events: AuditEvent[] }) {
  return (
    <Card title={`Audit trail (${events.length} events, append-only)`}>
      <ol className="max-h-96 space-y-1 overflow-y-auto text-xs">
        {events.map((e) => {
          const agent = typeof e.payload?.agent === "string" ? e.payload.agent : null;
          return (
            <li key={e.id} className="flex gap-2">
              <span className="w-36 shrink-0 text-slate-400">{when(e.ts)}</span>
              <span className="w-14 shrink-0 text-slate-500">{e.actor_type}</span>
              <span className="font-mono">{e.event_type}</span>
              {agent && <Badge tone={AGENT_TONE[agent] ?? "slate"}>{AGENT_NAMES[agent] ?? agent}</Badge>}
            </li>
          );
        })}
      </ol>
    </Card>
  );
}

export function TraceStrip({ nodes }: { nodes: string[] }) {
  return (
    <div className="flex flex-wrap items-center gap-1">
      {nodes.map((n, i) => (
        <span key={i} className="flex items-center gap-1">
          <Badge tone={AGENT_TONE[NODE_AGENT[n] ?? "supervisor"] ?? "slate"}>{n.replaceAll("_", " ")}</Badge>
          {i < nodes.length - 1 && <span className="text-slate-300">→</span>}
        </span>
      ))}
    </div>
  );
}
