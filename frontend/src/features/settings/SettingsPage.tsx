import { ApiErrorState } from "@/components/common/ApiErrorState";
import { LoadingState } from "@/components/common/LoadingState";
import { Button } from "@/components/ui/Button";
import { Select } from "@/components/ui/Field";
import { PageHeader } from "@/components/ui/PageHeader";
import { Panel } from "@/components/ui/Panel";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/ui/Table";
import {
  useActiveModel,
  useEffectiveModels,
  useModelConfiguration,
  useModels,
  useSystemStatus,
  useUpdateActiveModel,
} from "@/lib/api/queries";
import type { EffectiveModel, ModelSource } from "@/types/api";
import { RefreshCw, Save } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { AccuracySection } from "./AccuracySection";
import { McpSection } from "./McpSection";
import { ThemeSection } from "./ThemeSection";

const sourceLabels: Record<ModelSource, string> = {
  task: "Task override",
  capability: "Capability override",
  primary: "Primary",
  embedding: "Embedding setting",
};

export function SettingsPage() {
  const status = useSystemStatus();
  const activeModel = useActiveModel();

  if (status.isLoading || activeModel.isLoading) {
    return <LoadingState label="Loading settings" />;
  }

  if (status.isError) {
    return <ApiErrorState error={status.error} />;
  }

  if (activeModel.isError) {
    return <ApiErrorState error={activeModel.error} />;
  }

  return (
    <section className="animate-fade-in space-y-6">
      <PageHeader title="Settings" description="Application configuration." />
      <Panel title="Models">
        <div className="space-y-8">
          <PrimaryModel />
          <EffectiveModels />
        </div>
      </Panel>
      <ThemeSection />
      <McpSection />
      <AccuracySection />
    </section>
  );
}

function PrimaryModel() {
  const status = useSystemStatus();
  const activeModel = useActiveModel();
  const effectiveModels = useEffectiveModels();
  const models = useModels();
  const updateActiveModel = useUpdateActiveModel();
  const [selectedModel, setSelectedModel] = useState<string | null>(null);

  const canSave =
    Boolean(selectedModel) &&
    selectedModel !== activeModel.data?.active_model &&
    !updateActiveModel.isPending;
  const modelValue =
    selectedModel ??
    activeModel.data?.active_model ??
    models.data?.models.at(0)?.name ??
    "";

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        if (!modelValue) {
          return;
        }
        updateActiveModel.mutate(
          {
            model: modelValue,
          },
          {
            onSuccess: () => {
              setSelectedModel(null);
              toast.success("Active model updated");
            },
          },
        );
      }}
    >
      <h3 className="text-sm font-semibold text-foreground">Primary model</h3>
      <p className="mt-1 text-sm text-muted-foreground">
        Provider: {activeModel.data?.active_provider ?? status.data?.active_provider}
      </p>
      <ChatOverrideNote models={effectiveModels.data?.models ?? []} />
      <div className="mt-4 flex flex-col gap-3 md:flex-row">
        <Select
          aria-label="Primary model"
          value={modelValue}
          onChange={(event) => setSelectedModel(event.target.value)}
          className="min-w-0 flex-1"
        >
          {models.data?.models.length ? (
            models.data.models.map((model) => (
              <option key={model.name} value={model.name}>
                {model.name}
              </option>
            ))
          ) : (
            <option value="">No installed models</option>
          )}
        </Select>
        <Button type="submit" disabled={!canSave}>
          {updateActiveModel.isPending ? (
            <RefreshCw className="h-4 w-4 animate-spin" aria-hidden="true" />
          ) : (
            <Save className="h-4 w-4" aria-hidden="true" />
          )}
          Save
        </Button>
      </div>
      {models.isError ? (
        <div className="mt-3">
          <ApiErrorState error={models.error} />
        </div>
      ) : null}
      {updateActiveModel.isError ? (
        <div className="mt-3">
          <ApiErrorState error={updateActiveModel.error} />
        </div>
      ) : null}
    </form>
  );
}

function ChatOverrideNote({ models }: { models: EffectiveModel[] }) {
  // The picker sets the *primary* model; say so when chat ignores it.
  const chat = models.find((model) => model.operation === "chat.answer");

  if (!chat || chat.source === "primary") {
    return null;
  }

  return (
    <p className="mt-2 text-xs text-warning">
      Chat uses {chat.provider}/{chat.model} from a {sourceLabels[chat.source].toLowerCase()}.
      Saving here changes the primary model, used wherever no override applies.
    </p>
  );
}

function EffectiveModels() {
  const effective = useEffectiveModels();
  const configuration = useModelConfiguration();

  const missingKeys = Object.entries(configuration.data?.api_keys_present ?? {})
    .filter(([, present]) => !present)
    .map(([provider]) => provider);

  return (
    <div>
      <h3 className="text-sm font-semibold text-foreground">Effective models</h3>
      <p className="mt-1 text-sm text-muted-foreground">
        The model each operation uses and the setting it comes from. A task
        override beats a capability override, which beats the primary model.
      </p>
      {effective.isError ? (
        <div className="mt-3">
          <ApiErrorState error={effective.error} />
        </div>
      ) : null}
      {effective.data ? (
        <div className="mt-4 overflow-x-auto">
          <Table className="min-w-[480px]">
            <THead>
              <Tr>
                <Th>Operation</Th>
                <Th>Model</Th>
                <Th>Provider</Th>
                <Th>Source</Th>
              </Tr>
            </THead>
            <TBody>
              {effective.data.models.map((model) => (
                <Tr key={model.operation}>
                  <Td className="font-mono">{model.operation}</Td>
                  <Td className="font-mono">
                    {model.model}
                    {model.think === false ? (
                      <span className="ml-2 font-sans text-xs text-muted-foreground">
                        thinking off
                      </span>
                    ) : null}
                    {model.think === true ? (
                      <span className="ml-2 font-sans text-xs text-muted-foreground">
                        thinking on
                      </span>
                    ) : null}
                  </Td>
                  <Td>
                    {model.provider}{" "}
                    <span className="text-muted-foreground">({model.provider_type})</span>
                  </Td>
                  <Td>{sourceLabels[model.source]}</Td>
                </Tr>
              ))}
            </TBody>
          </Table>
        </div>
      ) : null}
      {missingKeys.length ? (
        <p className="mt-3 text-sm text-warning">
          Missing API key for: {missingKeys.join(", ")}. Set the environment
          variable named in the configuration and restart RIP.
        </p>
      ) : null}
      {configuration.data ? (
        <p className="mt-3 text-xs text-muted-foreground">
          {configuration.data.saved
            ? "Configuration file: "
            : "Using defaults from RIP_OLLAMA_* settings. Save a configuration to "}
          <span className="break-anywhere font-mono" title={configuration.data.path}>
            {configuration.data.display_path ?? configuration.data.path}
          </span>
          {configuration.data.saved ? "" : " to add hosted providers or overrides."}{" "}
          Changing the embedding model requires reindexing.
        </p>
      ) : null}
    </div>
  );
}
