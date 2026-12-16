import Link from "next/link";
import { Suspense } from "react";
import { apiGet, type CaseSummary } from "@/lib/api";
import { Label, Muted, when } from "@/components/ui";

const FILTERS: { label: string; query: string }[] = [
  { label: "Needs review", query: "status=awaiting_review" },
  { label: "New", query: "status=new" },
  { label: "Escalated", query: "status=escalated" },
  { label: "On hold", query: "status=on_hold" },
  { label: "High risk", query: "risk=high" },
  { label: "All", query: "" },
];

async function CaseTable({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const sp = await searchParams;
  const qs = new URLSearchParams();
  for (const key of ["status", "risk", "case_type", "q"]) {
    const v = sp[key];
    if (typeof v === "string" && v) qs.set(key, v);
  }
  const current = qs.toString();
  const cases = await apiGet<CaseSummary[]>(`/api/v1/cases${current ? `?${current}` : ""}`);
  return (
    <>
      <div className="mt-4 flex flex-wrap gap-2">
        {FILTERS.map((f) => (
          <Link
            key={f.label}
            href={`/cases${f.query ? `?${f.query}` : ""}`}
            className={`rounded-full px-3 py-1 text-sm ring-1 ${current === f.query ? "bg-slate-900 text-white ring-slate-900" : "bg-white text-slate-700 ring-slate-300"}`}
          >
            {f.label}
          </Link>
        ))}
      </div>
      {cases === null ? (
        <p className="mt-4 text-sm text-amber-700">Backend not reachable.</p>
      ) : cases.length === 0 ? (
        <div className="mt-6">
          <Muted>No cases match. Seed demo data with `make seed`, or create a case.</Muted>
        </div>
      ) : (
        <table className="mt-6 w-full text-left text-sm">
          <thead className="text-slate-500">
            <tr>
              <th className="py-2">Reference</th>
              <th>Applicant</th>
              <th>Type</th>
              <th>Status</th>
              <th>Risk</th>
              <th>Created</th>
            </tr>
          </thead>
          <tbody>
            {cases.map((c) => (
              <tr key={c.id} className="border-t border-slate-200 hover:bg-slate-50">
                <td className="py-2 font-mono">
                  <Link href={`/cases/${c.id}`} className="text-sky-700 hover:underline">
                    {c.reference}
                  </Link>
                </td>
                <td>{String(c.application?.full_name ?? "-")}</td>
                <td>{c.case_type.replaceAll("_", " ")}</td>
                <td>
                  <Label value={c.status} />
                </td>
                <td>
                  <Label value={c.risk_rating} />
                </td>
                <td className="text-slate-500">{when(c.created_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

export default function CasesPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  return (
    <div>
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold">Case queue</h1>
        <Link href="/cases/new" className="rounded bg-slate-900 px-3 py-1.5 text-sm text-white">
          New case
        </Link>
      </div>
      <p className="mt-1 text-sm text-slate-500">Riskiest first, then oldest. Open a case to see what the agents found.</p>
      <Suspense fallback={<p className="mt-4 text-sm text-slate-500">Loading cases…</p>}>
        <CaseTable searchParams={searchParams} />
      </Suspense>
    </div>
  );
}
