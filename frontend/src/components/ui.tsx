import type { ReactNode } from "react";

const tones: Record<string, string> = {
  red: "bg-red-50 text-red-700 ring-red-200",
  amber: "bg-amber-50 text-amber-800 ring-amber-200",
  green: "bg-emerald-50 text-emerald-700 ring-emerald-200",
  blue: "bg-sky-50 text-sky-700 ring-sky-200",
  slate: "bg-slate-100 text-slate-700 ring-slate-200",
  violet: "bg-violet-50 text-violet-700 ring-violet-200",
};

export function Badge({ tone = "slate", children }: { tone?: keyof typeof tones | string; children: ReactNode }) {
  return <span className={`inline-flex items-center rounded px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${tones[tone] ?? tones.slate}`}>{children}</span>;
}

export function toneFor(value: string | null | undefined): string {
  switch (value) {
    case "critical":
    case "high":
    case "escalate":
    case "escalated":
    case "reject":
    case "rejected":
    case "failed":
    case "block":
      return "red";
    case "major":
    case "medium":
    case "hold":
    case "on_hold":
    case "request_documents":
    case "awaiting_review":
    case "proposed":
    case "revise":
    case "repaired":
    case "warn":
      return "amber";
    case "low":
    case "approve":
    case "approved":
    case "executed":
    case "completed":
    case "pass":
      return "green";
    case "minor":
    case "running":
    case "in_progress":
      return "blue";
    default:
      return "slate";
  }
}

export function Label({ value }: { value: string | null | undefined }) {
  if (!value) return <span className="text-slate-400">-</span>;
  return <Badge tone={toneFor(value)}>{value.replaceAll("_", " ")}</Badge>;
}

export function Card({ title, children, right }: { title?: ReactNode; children: ReactNode; right?: ReactNode }) {
  return (
    <section className="rounded-lg border border-slate-200 bg-white p-5 shadow-sm">
      {(title || right) && (
        <div className="mb-3 flex items-center justify-between gap-4">
          <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-500">{title}</h2>
          {right}
        </div>
      )}
      {children}
    </section>
  );
}

export function Muted({ children }: { children: ReactNode }) {
  return <p className="text-sm text-slate-500">{children}</p>;
}

export function pct(v: number | null | undefined): string {
  return v === null || v === undefined ? "-" : `${(v * 100).toFixed(1)}%`;
}

export function num(v: number | null | undefined, digits = 3): string {
  return v === null || v === undefined ? "-" : Number.isInteger(v) ? String(v) : v.toFixed(digits);
}

export function when(iso: string | null | undefined): string {
  return iso ? new Date(iso).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" }) : "-";
}

export const AGENT_NAMES: Record<string, string> = {
  supervisor: "Supervisor",
  document_intelligence: "Document Intelligence",
  investigation: "Investigation & Analytics",
  policy_rag: "Policy & RAG",
  action: "Action & Integration",
  critic: "Evaluator & Critic",
  overall: "Overall",
};

export const NODE_AGENT: Record<string, string> = {
  intake: "supervisor",
  extract: "document_intelligence",
  cross_check: "investigation",
  analytics: "investigation",
  retrieve_policy: "policy_rag",
  assess: "investigation",
  propose_actions: "action",
  critic: "critic",
  await_review: "supervisor",
  execute: "supervisor",
  close: "supervisor",
  fail_safe: "supervisor",
};

export const AGENT_TONE: Record<string, string> = {
  supervisor: "slate",
  document_intelligence: "blue",
  investigation: "violet",
  policy_rag: "green",
  action: "amber",
  critic: "red",
};

const COUNT_METRIC = /(_ms|_usd|count|tokens|steps|calls|issues|misses|escalated)$/;

export function metric(name: string, v: number | null | undefined): string {
  if (v === null || v === undefined) return "—";
  return COUNT_METRIC.test(name) ? num(v, 2) : pct(v);
}
