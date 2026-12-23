import { FluentProvider } from "@fluentui/react-components";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { lightTheme } from "../theme";
import { TokensPage } from "./TokensPage";

it("shows a new token once and lists it by name only", async () => {
  const row = {
    id: "t1",
    name: "Nightly report",
    scope: "read",
    project_id: null,
    created_at: "2026-12-23T10:00:00Z",
    expires_at: "2027-03-23T10:00:00Z",
    last_used_at: null,
  };
  let created = false;
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
    const req = input as Request;
    if (req.url.includes("/projects"))
      return new Response(JSON.stringify({ items: [], total: 0, limit: 200, offset: 0 }));
    if (req.method === "POST") {
      created = true;
      return new Response(JSON.stringify({ ...row, token: "asw_example" }), { status: 201 });
    }
    return new Response(JSON.stringify(created ? [row] : []));
  }) as typeof fetch;
  render(
    <FluentProvider theme={lightTheme}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <TokensPage />
      </QueryClientProvider>
    </FluentProvider>,
  );
  expect(await screen.findByText("No active tokens")).toBeInTheDocument();
  const button = screen.getByRole("button", { name: "Create token" });
  expect(button).toBeDisabled();
  fireEvent.change(screen.getByPlaceholderText("Nightly report"), { target: { value: "Nightly report" } });
  fireEvent.click(button);
  expect(await screen.findByText("asw_example")).toBeInTheDocument();
  expect(await screen.findByRole("button", { name: "Revoke Nightly report" })).toBeInTheDocument();
});
