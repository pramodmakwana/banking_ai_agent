export type CaseSummary = {
  id: string;
  reference: string;
  case_type: string;
  status: string;
  risk_rating: string | null;
  customer_ref: string | null;
  application_date: string | null;
  application: Record<string, unknown>;
  created_at: string;
  updated_at: string;
};

export type StageTarget = { stage: string; provider: string; model: string };

export type User = { id: string; email: string; display_name: string; role: string };

export type Field = { value: unknown; confidence?: number | null; page?: number | null; evidence?: string | null };

export type DocumentInfo = {
  id: string;
  filename: string;
  mime_type: string;
  size_bytes: number;
  doc_type: string | null;
  classification_confidence: number | null;
  fields: Record<string, Field>;
  validation: { rule: string; field: string | null; passed: boolean; severity: string; message: string }[];
  warnings: string[];
  method: string | null;
  url: string;
};

export type Discrepancy = {
  field: string;
  severity: "critical" | "major" | "minor";
  kind: string;
  values: Record<string, unknown>;
  explanation: string;
};

export type CriticIssue = { check: string; severity: string; message: string; target: string | null };

export type Recommendation = {
  risk_rating: string;
  decision: string;
  summary: string;
  discrepancies: Discrepancy[];
  citations: { citation: string; claim: string }[];
  proposed_actions: { tool: string; arguments: Record<string, unknown>; rationale: string; action_id: string | null }[];
  confidence: number;
  guardrails_applied: string[];
  policy_not_found: string[];
  critic_verdict: string | null;
  critic_issues: CriticIssue[];
};

export type Run = {
  id: string;
  case_id: string;
  status: string;
  trace_id: string | null;
  config: Record<string, unknown>;
  replay_of_id: string | null;
  replay_from_node: string | null;
  started_at: string;
  finished_at: string | null;
  steps: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  latency_ms: number;
  recommendation: Recommendation | null;
  error: string | null;
};

export type Action = {
  id: string;
  case_id: string;
  run_id: string | null;
  tool_name: string;
  arguments: Record<string, unknown>;
  edited_arguments: Record<string, unknown> | null;
  rationale: string | null;
  risk_level: string;
  status: string;
  approvals: { user_id: string; role: string; at: string }[];
  approvals_required: number;
  decision_reason: string | null;
  decided_at: string | null;
  executed_at: string | null;
  result: Record<string, unknown> | null;
};

export type RunDetail = Run & {
  trace: { step: number; node: string; created_at: string; status: string; errors: string[] }[];
  tool_calls: {
    id: string;
    step: number;
    tool_name: string;
    kind: string;
    arguments: Record<string, unknown>;
    status: string;
    error: string | null;
    latency_ms: number;
    created_at: string;
  }[];
  actions: Action[];
};

export type AuditEvent = {
  id: number;
  ts: string;
  actor_type: string;
  actor_id: string | null;
  event_type: string;
  trace_id: string | null;
  payload: Record<string, unknown>;
};

export type Note = { id: string; author: string; body: string; created_at: string };

export type Passage = { citation: string; chunk_id: string; policy_id: string; heading_path: string; text: string };

export type AgentInfo = { key: string; name: string; nodes: string[]; responsibility: string; skills: string };

export type EvalConfig = { key: string; name: string; system: string; dataset_version: string; budget_usd: number | null; description: string };

export type EvalRun = {
  id: string;
  name: string;
  dataset_version: string;
  git_commit: string | null;
  status: string;
  config: Record<string, unknown>;
  metrics: Record<string, number>;
  by_agent: Record<string, Record<string, number>>;
  cost_usd: number;
  latency_p50_ms: number;
  latency_p95_ms: number;
  progress: { done?: number; total?: number | null };
  error: string | null;
  started_at: string;
  finished_at: string | null;
};

export type EvalCase = {
  id: string;
  case_key: string;
  difficulty: string | null;
  passed: boolean;
  failures: string[];
  blamed_agent: string | null;
  scores: Record<string, Record<string, number>>;
  agent_run_id: string | null;
  cost_usd: number;
  latency_ms: number;
  error: string | null;
};

export type EvalCaseDetail = EvalCase & { expected: Record<string, unknown>; output: Record<string, unknown> };

export type Comparison = {
  base: EvalRun;
  candidate: EvalRun;
  metrics: { metric: string; base: number | null; candidate: number | null; delta: number | null; improved: boolean | null }[];
  flips: { case_key: string; base_passed: boolean; candidate_passed: boolean; blamed_agent: string | null }[];
  gate: { passed: boolean; failures: string[] };
  cost_delta_usd: number;
  latency_p50_delta_ms: number;
};
