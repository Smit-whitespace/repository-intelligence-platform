import { ApiErrorState } from "@/components/common/ApiErrorState";
import { CopyBlock } from "@/components/ui/CopyBlock";
import { Panel } from "@/components/ui/Panel";
import { useMcpConnection } from "@/lib/api/queries";
import { useProjectStore } from "@/stores/projectStore";

export function McpSection() {
  const project = useProjectStore((state) => state.activeProject);
  const connection = useMcpConnection(project?.root_directory ?? null);

  return (
    <Panel title="MCP">
      {project === null ? (
        <p className="text-sm text-muted-foreground">
          Open a project to get its connection commands
        </p>
      ) : (
        <div className="space-y-3">
          <p className="text-sm text-muted-foreground">
            Connect an agent to {project.name}
          </p>
          {connection.isError ? <ApiErrorState error={connection.error} /> : null}
          {connection.data ? (
            <>
              <CopyBlock label="Claude Code command" value={connection.data.claude_command} />
              <CopyBlock label=".mcp.json" value={connection.data.mcp_json} />
            </>
          ) : null}
        </div>
      )}
    </Panel>
  );
}
