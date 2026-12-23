import { Button, Field, Input, Text, makeStyles, tokens } from "@fluentui/react-components";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useOutletContext } from "react-router-dom";
import { api, unwrap, type Schemas } from "../api/client";
import { useAuth } from "../auth";
import { ErrorNotice } from "./common";

const useStyles = makeStyles({
  section: {
    display: "flex",
    flexDirection: "column",
    gap: tokens.spacingVerticalM,
    alignItems: "flex-start",
    marginBottom: tokens.spacingVerticalXXL,
  },
  form: { display: "flex", gap: tokens.spacingHorizontalM, alignItems: "flex-end", flexWrap: "wrap" },
  danger: {
    backgroundColor: tokens.colorPaletteRedBackground3,
    color: tokens.colorNeutralForegroundOnBrand,
    ":hover": {
      backgroundColor: tokens.colorPaletteRedForeground1,
      color: tokens.colorNeutralForegroundOnBrand,
    },
  },
});

/** Request or withdraw a project's deletion. Shown to its owners and to administrators. */
export function DeleteProject({ projectId }: { projectId: string }) {
  const s = useStyles();
  const qc = useQueryClient();
  const { project } = useOutletContext<Schemas["ProjectSummary"]>();
  const { me, rolesIn } = useAuth();
  const [typed, setTyped] = useState("");
  const path = { project_id: projectId };
  const refresh = () => {
    setTyped("");
    void qc.invalidateQueries({ queryKey: ["project", projectId] });
  };
  const request = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/projects/{project_id}/deletion", {
          params: { path },
          body: { confirm_key: typed.trim() },
        }),
      ),
    onSuccess: refresh,
  });
  const cancel = useMutation({
    mutationFn: () => unwrap(api.DELETE("/api/v1/projects/{project_id}/deletion", { params: { path } })),
    onSuccess: refresh,
  });

  if (!me?.is_admin && !rolesIn(projectId).includes("project_owner")) return null;
  const due = project.deletion_due_at;
  return (
    <section className={s.section} aria-labelledby="delete-h">
      <Text as="h2" id="delete-h" size={400} weight="semibold">
        Delete project
      </Text>
      {due ? (
        <>
          <Text>
            Everything in this project will be permanently deleted on {new Date(due).toLocaleString()}. Until
            then it is read-only.
          </Text>
          <Button onClick={() => cancel.mutate()} disabled={cancel.isPending}>
            Cancel deletion
          </Button>
        </>
      ) : (
        <>
          <Text>
            Deletes documents, requirements, designs, runs, releases and repository copies after a grace
            period. The audit trail is kept. Remote repositories and work items in other tools are not
            touched.
          </Text>
          <form
            className={s.form}
            aria-label="Delete project"
            onSubmit={(e) => {
              e.preventDefault();
              request.mutate();
            }}
          >
            <Field label={`Type ${project.key} to confirm`}>
              <Input value={typed} autoComplete="off" onChange={(_, d) => setTyped(d.value)} />
            </Field>
            <Button
              type="submit"
              className={typed.trim() === project.key ? s.danger : undefined}
              disabled={typed.trim() !== project.key || request.isPending}
            >
              Delete project
            </Button>
          </form>
        </>
      )}
      {(request.error || cancel.error) && <ErrorNotice error={request.error ?? cancel.error} />}
    </section>
  );
}
