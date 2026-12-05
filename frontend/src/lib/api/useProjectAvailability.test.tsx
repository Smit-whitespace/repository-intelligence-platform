import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";
import { api } from "./endpoints";
import { ApiError } from "./errors";
import { useProjectAvailability } from "./queries";

vi.mock("./endpoints", () => ({ api: { projectInfo: vi.fn() } }));

describe("useProjectAvailability", () => {
  it("reports missing when a refetch fails with 404 after a success", async () => {
    const info = { name: "p", root_directory: "/p", storage_directory: "/p/.rip", created_at: "x" };
    vi.mocked(api.projectInfo).mockResolvedValueOnce(info);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );

    const { result } = renderHook(() => useProjectAvailability("/p"), { wrapper });
    await waitFor(() => expect(result.current).toBe("available"));

    vi.mocked(api.projectInfo).mockRejectedValueOnce(new ApiError("gone", 404));
    await client.refetchQueries();
    await waitFor(() => expect(result.current).toBe("missing"));
  });
});
