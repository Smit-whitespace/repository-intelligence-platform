import { ApiErrorState } from "@/components/common/ApiErrorState";
import { Panel } from "@/components/ui/Panel";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/ui/Table";
import { useEvalRuns } from "@/lib/api/queries";
import type { EvalRun } from "@/types/api";

type Format = "percent" | "decimal" | "count";
// `fallback` is the key to show when a run has no `key`, such as a run saved before it existed.
type Metric = { label: string; key: string; format: Format; fallback?: string };

const metrics: Record<EvalRun["kind"], Metric[]> = {
  retrieval: [
    { label: "Hit@1", key: "hit_at_1", format: "percent" },
    { label: "Hit@3", key: "hit_at_3", format: "percent" },
    { label: "MRR", key: "mrr", format: "decimal" },
    { label: "Recall", key: "recall", format: "percent" },
    { label: "Questions", key: "cases", format: "count" },
  ],
  answers: [
    { label: "Coverage", key: "coverage", format: "percent" },
    { label: "Invented names", key: "answers_with_invented_names", format: "percent" },
    { label: "Refusals", key: "refusals", format: "percent" },
    { label: "Claims cited", key: "cited_claims", format: "percent" },
    {
      label: "Claims per answer",
      key: "claims_per_answer_median",
      fallback: "claims_per_answer",
      format: "decimal",
    },
    { label: "Answers", key: "answers", format: "count" },
  ],
  review: [
    { label: "Planted recall", key: "planted_recall", format: "percent" },
    { label: "Clean false alarms", key: "clean_false_alarms", format: "count" },
    { label: "False alarms per commit", key: "false_alarms_per_commit", format: "decimal" },
  ],
  citations: [
    { label: "Not supported by the cited code", key: "unsupported", format: "percent" },
    { label: "Labelled by Claude", key: "labelled", format: "count" },
    { label: "Checked by a person", key: "owner_checked", format: "count" },
    { label: "Disagreed", key: "owner_disagreed", format: "count" },
  ],
};

const kindTitles: Record<EvalRun["kind"], string> = {
  retrieval: "Retrieval",
  answers: "Answers",
  review: "Review",
  citations: "Citations",
};

function formatValue(value: number, format: Format) {
  if (format === "percent") {
    return `${Math.round(value * 100)}%`;
  }
  if (format === "decimal") {
    return value.toFixed(2);
  }
  return String(value);
}

function valueOf(run: EvalRun, metric: Metric) {
  return run.summary[metric.key] ?? (metric.fallback ? run.summary[metric.fallback] : undefined);
}

function RunTable({ run }: { run: EvalRun }) {
  const shown = (metrics[run.kind] ?? []).filter((metric) => valueOf(run, metric) !== undefined);
  const details = [
    new Date(run.finished_at).toLocaleDateString(),
    run.set,
    run.model,
  ].filter(Boolean);

  return (
    <div>
      <h3 className="text-sm font-medium text-foreground">{kindTitles[run.kind]}</h3>
      <p className="mt-0.5 text-xs text-muted-foreground">{details.join(" · ")}</p>
      <Table className="mt-2">
        <THead>
          <Tr>
            <Th>Metric</Th>
            <Th className="text-right">Value</Th>
          </Tr>
        </THead>
        <TBody>
          {shown.map((metric) => (
            <Tr key={metric.key}>
              <Td>{metric.label}</Td>
              <Td numeric>{formatValue(valueOf(run, metric) as number, metric.format)}</Td>
            </Tr>
          ))}
        </TBody>
      </Table>
    </div>
  );
}

export function AccuracySection() {
  const evalRuns = useEvalRuns();
  const runs = evalRuns.data?.runs ?? [];

  return (
    <Panel title="Accuracy">
      {evalRuns.isError ? <ApiErrorState error={evalRuns.error} /> : null}
      {evalRuns.data && runs.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          No eval runs yet. Run <code className="font-mono">python -m eval --root &lt;path&gt;</code>{" "}
          from <code className="font-mono">backend/</code>; results are saved to{" "}
          <code className="font-mono">.eval-runs/</code>.
        </p>
      ) : null}
      <div className="space-y-6">
        {runs.map((run) => (
          <RunTable key={run.kind} run={run} />
        ))}
      </div>
    </Panel>
  );
}
