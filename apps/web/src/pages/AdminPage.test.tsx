import { FluentProvider } from "@fluentui/react-components";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { lightTheme } from "../theme";
import { AdminPage } from "./AdminPage";

const auth = { me: { id: "me", is_admin: true } };
vi.mock("../auth", () => ({ useAuth: () => auth }));

const person = {
  id: "u1",
  email: "sam@example.dev",
  display_name: "Sam Lee",
  is_admin: false,
  is_active: true,
  scim_managed: false,
  admin_source: null,
  created_at: "2026-12-23T10:00:00Z",
  projects: 1,
};
let sent: { method: string; url: string; body: string }[] = [];

function show() {
  sent = [];
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
    const req = input as Request;
    if (req.method !== "GET") sent.push({ method: req.method, url: req.url, body: await req.text() });
    const detail = {
      ...person,
      groups: [],
      memberships: [
        { project_id: "p", project_key: "PAY", project_name: "Payments", role: "qa", source: "manual" },
      ],
      identities: [],
      active_sessions: 1,
      active_tokens: 0,
    };
    if (req.url.includes("/auth/providers")) return Response.json({ providers: [], token_sign_in: true });
    if (/users\/u1/.test(req.url)) return Response.json(detail);
    return Response.json({ items: [person], total: 1, limit: 50, offset: 0 });
  });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <FluentProvider theme={lightTheme}>
        <AdminPage />
      </FluentProvider>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  auth.me = { id: "me", is_admin: true };
});

it("deactivates a person", async () => {
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Manage Sam Lee" }));
  expect(await screen.findByText(/qa in Payments/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Deactivate" }));
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toMatchObject({ method: "PATCH", body: '{"is_active":false}' });
});

it("does not let administrators change their own access", async () => {
  auth.me = { id: "u1", is_admin: true };
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Manage Sam Lee" }));
  expect(await screen.findByRole("button", { name: "Deactivate" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Make administrator" })).toBeDisabled();
});

it("shows nothing to others", () => {
  auth.me = { id: "me", is_admin: false };
  show();
  expect(screen.getByText("This page is for administrators")).toBeInTheDocument();
  expect(fetch).not.toHaveBeenCalled();
});
