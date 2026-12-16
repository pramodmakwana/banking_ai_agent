import { Suspense } from "react";
import { AGENT_TONE, Badge, Card } from "@/components/ui";
import { apiGet, type AgentInfo } from "@/lib/api";

async function AgentList() {
  const data = await apiGet<{ nodes: string[]; agents: AgentInfo[] }>("/api/v1/agents");
  if (!data) return <p className="text-sm text-amber-700">Backend not reachable.</p>;
  return (
    <div className="grid gap-4 md:grid-cols-2">
      {data.agents.map((a) => (
        <Card key={a.key}>
          <div className="flex items-center gap-2">
            <Badge tone={AGENT_TONE[a.key] ?? "slate"}>{a.name}</Badge>
          </div>
          <p className="mt-2 text-sm text-slate-800">{a.responsibility}</p>
          <p className="mt-2 text-xs text-slate-500">Skills: {a.skills}</p>
          <p className="mt-1 font-mono text-xs text-slate-500">nodes: {a.nodes.join(", ")}</p>
        </Card>
      ))}
    </div>
  );
}

const FLOW = `intake → extract → cross_check → analytics → retrieve_policy → assess → propose_actions → critic
                                                                    ↑                          │
                                                                    └──── revise (max 2) ──────┘
critic (pass or repaired) → await_review ⏸ human approves, edits, rejects or escalates → execute → close`;

export default function AgentsPage() {
  return (
    <div className="space-y-5">
      <h1 className="text-2xl font-semibold">How the agents work</h1>
      <p className="max-w-3xl text-slate-600">
        Five agents share one case state. They never call each other: a deterministic supervisor (a LangGraph state machine)
        decides who runs next, checkpoints every step, sends drafts back from the critic at most twice, pauses for a human,
        and escalates to a person if anything fails. Only actions a human approved are executed, through REST or MCP tools,
        and every step is written to an append-only audit log.
      </p>
      <Card title="Flow">
        <pre className="overflow-x-auto text-xs leading-6 text-slate-700">{FLOW}</pre>
      </Card>
      <Suspense fallback={<p className="text-sm text-slate-500">Loading…</p>}>
        <AgentList />
      </Suspense>
    </div>
  );
}
