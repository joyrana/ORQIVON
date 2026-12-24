import { FluentProvider } from "@fluentui/react-components";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Outlet, Route, Routes } from "react-router-dom";
import { lightTheme } from "../theme";
import { DeleteProject } from "./DeleteProject";

const auth = { roles: ["project_owner"], admin: false };
vi.mock("../auth", () => ({
  useAuth: () => ({ can: () => auth.roles.includes("project_owner"), me: { is_admin: auth.admin } }),
}));

function renderFor(deletion_due_at: string | null) {
  const fetch = vi.fn(async () => new Response("{}", { status: 200 }));
  globalThis.fetch = fetch as unknown as typeof globalThis.fetch;
  render(
    <FluentProvider theme={lightTheme}>
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <Routes>
            <Route element={<Outlet context={{ project: { key: "PAY", deletion_due_at } }} />}>
              <Route path="*" element={<DeleteProject projectId="p1" />} />
            </Route>
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    </FluentProvider>,
  );
  return fetch;
}

describe("DeleteProject", () => {
  beforeEach(() => {
    auth.roles = ["project_owner"];
    auth.admin = false;
  });

  it("stays disabled until the project's key is typed", async () => {
    const fetch = renderFor(null);
    const button = screen.getByRole("button", { name: "Delete project" });
    expect(button).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Type PAY to confirm"), { target: { value: "PAX" } });
    expect(button).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Type PAY to confirm"), { target: { value: "PAY" } });
    fireEvent.click(button);
    await waitFor(() => expect(fetch).toHaveBeenCalled());
  });

  it("offers to withdraw a pending deletion", () => {
    renderFor("2027-01-05T10:00:00Z");
    expect(screen.getByRole("button", { name: "Cancel deletion" })).toBeEnabled();
    expect(screen.queryByLabelText(/to confirm/)).not.toBeInTheDocument();
  });

  it("is hidden from people who cannot delete the project", () => {
    auth.roles = ["engineer"];
    renderFor(null);
    expect(screen.queryByText("Delete project")).not.toBeInTheDocument();
  });
});
