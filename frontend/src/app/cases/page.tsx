import { Suspense } from "react";
import { apiGet, type CaseSummary } from "@/lib/api";

async function CaseTable() {
  const cases = await apiGet<CaseSummary[]>("/api/v1/cases");
  if (cases === null) return <p className="mt-4 text-sm text-amber-700">Backend not reachable.</p>;
  if (cases.length === 0) return <p className="mt-4 text-sm text-slate-500">No cases yet.</p>;
  return (
    <table className="mt-6 w-full text-left text-sm">
      <thead className="text-slate-500">
        <tr>
          <th className="py-2">Reference</th>
          <th>Type</th>
          <th>Status</th>
          <th>Risk</th>
          <th>Created</th>
        </tr>
      </thead>
      <tbody>
        {cases.map((c) => (
          <tr key={c.id} className="border-t border-slate-200">
            <td className="py-2 font-mono">{c.reference}</td>
            <td>{c.case_type.replaceAll("_", " ")}</td>
            <td>{c.status.replaceAll("_", " ")}</td>
            <td>{c.risk_rating ?? "-"}</td>
            <td>{new Date(c.created_at).toLocaleString()}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export default function CasesPage() {
  return (
    <div>
      <h1 className="text-2xl font-semibold">Case queue</h1>
      <Suspense fallback={<p className="mt-4 text-sm text-slate-500">Loading cases…</p>}>
        <CaseTable />
      </Suspense>
    </div>
  );
}
