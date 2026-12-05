import { ApiErrorState } from "@/components/common/ApiErrorState";
import { EmptyState } from "@/components/common/EmptyState";
import { LoadingState } from "@/components/common/LoadingState";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Input, Textarea } from "@/components/ui/Field";
import { PageHeader } from "@/components/ui/PageHeader";
import { Panel } from "@/components/ui/Panel";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/ui/Table";
import {
  usePlanProposal,
  useProposalAction,
  useProposals,
  useRunValidation,
  useSaveValidationConfig,
  useValidationConfig,
} from "@/lib/api/queries";
import { cn } from "@/lib/utils/cn";
import { useProjectStore } from "@/stores/projectStore";
import { useUiStore } from "@/stores/uiStore";
import type {
  EditProposal,
  ProposalStatus,
  ValidationReport,
} from "@/types/api";
import { Check, RefreshCw, RotateCcw, Sparkles, X } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { commandsToText, textToCommands } from "./commandLine";
import { firstChangedLine } from "./firstChangedLine";

const statusTones = {
  pending: "accent",
  applied: "success",
  rejected: "neutral",
  rolled_back: "warning",
} as const satisfies Record<ProposalStatus, "accent" | "success" | "neutral" | "warning">;

const statusLabels: Record<ProposalStatus, string> = {
  pending: "Pending review",
  applied: "Applied",
  rejected: "Rejected",
  rolled_back: "Rolled back",
};

export function EditingPage() {
  const activeProject = useProjectStore((state) => state.activeProject);
  const root = activeProject?.root_directory ?? null;

  return (
    <section className="animate-fade-in space-y-8">
      <PageHeader
        title="Editing"
        description="Describe a change, review the diff, then apply it. Every apply takes a snapshot and can be rolled back."
      />
      {root ? (
        <EditingWorkspace root={root} />
      ) : (
        <EmptyState
          title="No project open"
          description="Open a project before proposing code changes."
        />
      )}
    </section>
  );
}

function EditingWorkspace({ root }: { root: string }) {
  const proposals = useProposals(root);
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const items = proposals.data?.proposals ?? [];
  const selected =
    items.find((proposal) => proposal.proposal_id === selectedId) ??
    items.at(0) ??
    null;

  return (
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]">
      <div className="space-y-4">
        <PlanPanel root={root} onProposed={setSelectedId} />
        {/* Keyed by root, so unsaved edits never carry over between projects. */}
        <ValidationPanel key={root} root={root} />
      </div>
      <div className="space-y-4">
        <Panel title="Proposals">
          {proposals.isLoading ? <LoadingState label="Loading proposals" /> : null}
          {proposals.isError ? <ApiErrorState error={proposals.error} /> : null}
          {proposals.data && !items.length ? (
            <p className="mt-3 text-sm text-muted-foreground">
              No proposals yet. Describe a change, or let an agent propose one
              over MCP.
            </p>
          ) : null}
          <p className="mt-3 text-xs text-muted-foreground">
            Proposals belong to a project. To review an agent&apos;s proposal,
            open the repository its MCP server works on.
          </p>
          <ul className="mt-3 space-y-2">
            {items.map((proposal) => {
              const isSelected = proposal.proposal_id === selected?.proposal_id;
              return (
                <li key={proposal.proposal_id}>
                  {/*
                    Selection is the raised surface and an accent bar, not a
                    tinted fill: the status badge and the grey details keep
                    their contrast on it in every theme.
                  */}
                  <button
                    type="button"
                    aria-current={isSelected ? "true" : undefined}
                    onClick={() => setSelectedId(proposal.proposal_id)}
                    className={cn(
                      "relative w-full rounded-[var(--radius-sm)] border px-3 py-2 text-left transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-focus",
                      isSelected
                        ? "border-accent bg-surface-raised"
                        : "border-border hover:border-border-strong",
                    )}
                  >
                    {isSelected ? (
                      <span
                        aria-hidden="true"
                        className="absolute inset-y-2 left-0 w-0.5 rounded-r bg-accent"
                      />
                    ) : null}
                    <div className="flex items-center justify-between gap-3">
                      <span className="min-w-0 truncate text-sm text-foreground">
                        {proposal.description || "(no description)"}
                      </span>
                      <StatusBadge status={proposal.status} />
                    </div>
                    <p className="mt-1 text-xs text-muted-foreground">
                      {proposal.files.length} file
                      {proposal.files.length === 1 ? "" : "s"} ·{" "}
                      {sourceLabel(proposal)}{" "}
                      · {new Date(proposal.created_at).toLocaleString()}
                    </p>
                  </button>
                </li>
              );
            })}
          </ul>
        </Panel>
        {selected ? (
          // Keyed so an error or checkbox state never carries over to
          // another proposal.
          <ProposalDetail
            key={selected.proposal_id}
            root={root}
            proposal={selected}
          />
        ) : null}
      </div>
    </div>
  );
}

function PlanPanel({
  root,
  onProposed,
}: {
  root: string;
  onProposed: (proposalId: string) => void;
}) {
  const plan = usePlanProposal();
  const [instruction, setInstruction] = useState("");
  const [files, setFiles] = useState("");

  return (
    <Panel title="Describe a change">
      <form
        className="mt-3 space-y-3"
        onSubmit={(event) => {
          event.preventDefault();
          plan.mutate(
            {
              repository_root: root,
              instruction,
              files: files
                .split(/[\n,]/)
                .map((file) => file.trim())
                .filter(Boolean),
            },
            {
              onSuccess: (proposal) => {
                onProposed(proposal.proposal_id);
                setInstruction("");
                toast.success("Proposal ready for review");
              },
            },
          );
        }}
      >
        <Textarea
          value={instruction}
          onChange={(event) => setInstruction(event.target.value)}
          placeholder="e.g. Add input validation to create_user in backend/app/users.py"
          rows={4}
        />
        <Input
          value={files}
          onChange={(event) => setFiles(event.target.value)}
          placeholder="Files to change (optional, comma-separated)"
        />
        <Button type="submit" disabled={!instruction.trim() || plan.isPending}>
          {plan.isPending ? (
            <RefreshCw className="h-4 w-4 animate-spin" aria-hidden="true" />
          ) : (
            <Sparkles className="h-4 w-4" aria-hidden="true" />
          )}
          Propose edits
        </Button>
        {plan.isError ? (
          <p className="whitespace-pre-wrap text-sm text-danger">
            {plan.error.message}
          </p>
        ) : null}
        <p className="text-xs text-muted-foreground">
          Uses the edit model shown in Settings. Nothing is written until you
          apply the proposal.
        </p>
      </form>
    </Panel>
  );
}

function ProposalDetail({
  root,
  proposal,
}: {
  root: string;
  proposal: EditProposal;
}) {
  const action = useProposalAction(root);
  const openFile = useUiStore((state) => state.openFile);
  const [validateAfter, setValidateAfter] = useState(true);

  const run = (kind: "apply" | "reject" | "rollback") =>
    action.mutate(
      { proposalId: proposal.proposal_id, action: kind, validateAfter },
      {
        onSuccess: (updated) => {
          const messages = {
            apply: "Proposal applied",
            reject: "Proposal rejected",
            rollback: "Proposal rolled back",
          };
          toast.success(messages[kind]);
          if (updated.validation?.ran && !updated.validation.passed) {
            toast.error("Validation failed after applying");
          }
        },
      },
    );

  return (
    <Panel title={proposal.description || "Proposal"}>
      <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <StatusBadge status={proposal.status} />
        <span className="font-mono">{proposal.proposal_id}</span>
      </div>
      {proposal.notes ? (
        <p className="mt-3 whitespace-pre-wrap text-sm text-foreground">
          {proposal.notes}
        </p>
      ) : null}
      <div className="mt-4 flex flex-wrap items-center gap-3">
        {proposal.status === "pending" ? (
          <>
            <Button onClick={() => run("apply")} disabled={action.isPending}>
              <Check className="h-4 w-4" aria-hidden="true" />
              Apply
            </Button>
            <Button
              variant="secondary"
              onClick={() => run("reject")}
              disabled={action.isPending}
            >
              <X className="h-4 w-4" aria-hidden="true" />
              Reject
            </Button>
            <label className="flex items-center gap-2 text-sm text-foreground">
              <input
                type="checkbox"
                checked={validateAfter}
                onChange={(event) => setValidateAfter(event.target.checked)}
              />
              Run validation after applying
            </label>
          </>
        ) : null}
        {proposal.status === "applied" ? (
          <Button
            variant="secondary"
            onClick={() => run("rollback")}
            disabled={action.isPending}
          >
            <RotateCcw className="h-4 w-4" aria-hidden="true" />
            Roll back
          </Button>
        ) : null}
      </div>
      {action.isError ? (
        <p className="mt-3 whitespace-pre-wrap text-sm text-danger">
          {action.error.message}
        </p>
      ) : null}
      {proposal.validation ? (
        <div className="mt-4">
          <ValidationResults report={proposal.validation} />
        </div>
      ) : null}
      <div className="mt-4 space-y-4">
        {proposal.files.map((file) => (
          <div key={file.path}>
            <p className="break-anywhere mb-1 font-mono text-xs text-foreground">
              {file.change === "modify" ? (
                <button
                  type="button"
                  className="text-accent underline-offset-2 hover:underline focus:outline-none focus-visible:ring-2 focus-visible:ring-focus"
                  onClick={() =>
                    openFile({
                      rootDirectory: root,
                      path: file.path,
                      line: firstChangedLine(file.diff),
                    })
                  }
                >
                  {file.path}
                </button>
              ) : (
                <span>{file.path}</span>
              )}{" "}
              <span className="text-success">+{file.added_lines}</span>{" "}
              <span className="text-danger">-{file.removed_lines}</span>
              {file.change === "create" ? (
                <span className="ml-2 text-muted-foreground">(new file)</span>
              ) : null}
            </p>
            <DiffView diff={file.diff} />
          </div>
        ))}
      </div>
    </Panel>
  );
}

/**
 * Added and removed lines are told apart by their tint and their +/-; the
 * text stays the foreground colour, which keeps AA contrast on the tints in
 * every theme (green or red text on them does not in Workbench light).
 */
function DiffView({ diff }: { diff: string }) {
  const lines = diff.replace(/\n$/, "").split("\n");

  return (
    <pre className="max-h-[480px] overflow-auto rounded-[var(--radius-sm)] border border-border bg-code-background p-3 font-mono text-xs leading-relaxed">
      {lines.map((line, index) => (
        <div
          key={index}
          className={cn(
            "whitespace-pre",
            line.startsWith("+++") || line.startsWith("---")
              ? "text-muted-foreground"
              : line.startsWith("@@")
                ? "text-accent"
                : line.startsWith("+")
                  ? "bg-diff-add/20 text-foreground"
                  : line.startsWith("-")
                    ? "bg-diff-remove/20 text-foreground"
                    : "text-foreground",
          )}
        >
          {line || " "}
        </div>
      ))}
    </pre>
  );
}

function ValidationPanel({ root }: { root: string }) {
  const config = useValidationConfig(root);
  const save = useSaveValidationConfig(root);
  const runNow = useRunValidation(root);
  const [text, setText] = useState<string | null>(null);

  const saved = config.data ? commandsToText(config.data.commands) : "";

  const value = text ?? saved;
  const untrusted = config.data?.trusted === false;

  return (
    <Panel title="Validation commands">
      <p className="mt-1 text-sm text-muted-foreground">
        One command per line, run in the repository root after applying
        (without a shell). Only commands saved here ever run; agents and
        repositories cannot set them.
      </p>
      {untrusted ? (
        <p className="mt-3 rounded-[var(--radius-sm)] border border-warning/40 p-2 text-sm text-warning">
          These commands came with the repository (they were not saved in
          this RIP installation), so they will not run. Review them
          carefully, then save to approve them.
        </p>
      ) : null}
      <Textarea
        value={value}
        onChange={(event) => setText(event.target.value)}
        placeholder={"pytest -q\nruff check ."}
        rows={3}
        className="mt-3 font-mono"
      />
      <div className="mt-3 flex flex-wrap gap-2">
        <Button
          variant="secondary"
          disabled={
            save.isPending ||
            (!untrusted && (text === null || text === saved))
          }
          onClick={() =>
            save.mutate(
              {
                commands: textToCommands(value, config.data?.commands ?? []),
              },
              {
                onSuccess: () => {
                  setText(null);
                  toast.success(
                    untrusted
                      ? "Validation commands approved"
                      : "Validation commands saved",
                  );
                },
              },
            )
          }
        >
          Save
        </Button>
        <Button
          variant="ghost"
          disabled={!saved || untrusted || runNow.isPending}
          onClick={() => runNow.mutate()}
        >
          {runNow.isPending ? (
            <RefreshCw className="h-4 w-4 animate-spin" aria-hidden="true" />
          ) : null}
          Run now
        </Button>
      </div>
      {save.isError ? (
        <p className="mt-3 text-sm text-danger">{save.error.message}</p>
      ) : null}
      {runNow.isError ? (
        <p className="mt-3 text-sm text-danger">{runNow.error.message}</p>
      ) : null}
      {runNow.data ? (
        <div className="mt-3">
          <ValidationResults report={runNow.data} />
        </div>
      ) : null}
    </Panel>
  );
}

function ValidationResults({ report }: { report: ValidationReport }) {
  if (!report.ran) {
    // Not run: either nothing is configured, or the commands were not
    // approved (the reason is in the first result).
    return (
      <p
        className={cn(
          "text-sm",
          report.results.length ? "text-warning" : "text-muted-foreground",
        )}
      >
        {report.results.at(0)?.output ??
          "No validation commands are configured for this project."}
      </p>
    );
  }

  return (
    <div className="space-y-2">
      <p
        className={cn(
          "text-sm font-medium",
          report.passed ? "text-success" : "text-danger",
        )}
      >
        Validation {report.passed ? "passed" : "failed"}
      </p>
      <Table>
        <THead>
          <Tr>
            <Th>Command</Th>
            <Th>Result</Th>
            <Th className="text-right">Time</Th>
          </Tr>
        </THead>
        <TBody>
          {report.results.map((result, index) => (
            <Tr key={`${index}-${result.name}`}>
              <Td className="break-anywhere font-mono text-xs">
                <details open={!result.passed}>
                  <summary className="cursor-pointer">{result.name}</summary>
                  <pre className="break-anywhere mt-2 max-h-64 overflow-auto whitespace-pre-wrap text-xs text-foreground">
                    {result.output || "(no output)"}
                  </pre>
                </details>
              </Td>
              <Td className="align-top">
                <Badge tone={result.passed ? "success" : "danger"}>
                  {result.passed ? "Passed" : "Failed"}
                </Badge>{" "}
                <span className="text-xs text-muted-foreground">
                  {result.timed_out
                    ? "timed out"
                    : `exit ${result.exit_code ?? "?"}`}
                </span>
              </Td>
              <Td numeric className="align-top text-xs">
                {(result.duration_ms / 1000).toFixed(1)}s
              </Td>
            </Tr>
          ))}
        </TBody>
      </Table>
    </div>
  );
}

function sourceLabel(proposal: EditProposal): string {
  switch (proposal.source) {
    case "planner":
      return proposal.model ? `edit model ${proposal.model}` : "edit model";
    case "agent":
      return "proposed by an agent (MCP)";
    case "client":
      return "proposed through the API";
  }
}

function StatusBadge({ status }: { status: ProposalStatus }) {
  return <Badge tone={statusTones[status]}>{statusLabels[status]}</Badge>;
}
