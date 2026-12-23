import {
  Button,
  Dropdown,
  Field,
  Input,
  MessageBar,
  MessageBarBody,
  MessageBarTitle,
  Option,
  Table,
  TableBody,
  TableCell,
  TableHeader,
  TableHeaderCell,
  TableRow,
  Text,
  makeStyles,
  tokens,
} from "@fluentui/react-components";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, unwrap } from "../api/client";
import { EmptyState, ErrorNotice, Loading, PageHeader } from "../components/common";

const useStyles = makeStyles({
  page: {
    width: "100%",
    maxWidth: "1000px",
    margin: "0 auto",
    boxSizing: "border-box",
    padding: `${tokens.spacingVerticalXL} 16px`,
    display: "flex",
    flexDirection: "column",
    gap: tokens.spacingVerticalL,
  },
  form: { display: "flex", gap: tokens.spacingHorizontalM, alignItems: "flex-end", flexWrap: "wrap" },
  scroll: { overflowX: "auto" },
  mono: { fontFamily: tokens.fontFamilyMonospace, wordBreak: "break-all" },
});

const SCOPES = {
  read: "Read only",
  write: "Read and write",
} as const;
const ALL = "all";

export function TokensPage() {
  const s = useStyles();
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const [scope, setScope] = useState<keyof typeof SCOPES>("read");
  const [days, setDays] = useState("90");
  const [projectId, setProjectId] = useState(ALL);
  const list = useQuery({
    queryKey: ["my-tokens"],
    queryFn: () => unwrap(api.GET("/api/v1/me/tokens")),
  });
  const projects = useQuery({
    queryKey: ["projects", "for-tokens"],
    queryFn: () => unwrap(api.GET("/api/v1/projects", { params: { query: { limit: 200 } } })),
  });
  const refresh = () => void qc.invalidateQueries({ queryKey: ["my-tokens"] });
  const create = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/me/tokens", {
          body: { name, scope, days: Number(days), project_id: projectId === ALL ? null : projectId },
        }),
      ),
    onSuccess: () => {
      setName("");
      refresh();
    },
  });
  const revoke = useMutation({
    mutationFn: (id: string) =>
      unwrap(api.DELETE("/api/v1/me/tokens/{token_id}", { params: { path: { token_id: id } } })),
    onSuccess: refresh,
  });
  const projectName = (id: string | null) =>
    id === null ? "All my projects" : (projects.data?.items.find((p) => p.id === id)?.name ?? "One project");

  return (
    <main id="main" className={s.page}>
      <PageHeader
        title="API tokens"
        description="For scripts and integrations. A token can never do more than you can, and cannot approve, manage members, accept security risks or delete projects."
      />
      <form
        className={s.form}
        aria-label="Create a token"
        onSubmit={(e) => {
          e.preventDefault();
          create.mutate();
        }}
      >
        <Field label="Name" required>
          <Input
            value={name}
            maxLength={100}
            placeholder="Nightly report"
            onChange={(_, d) => setName(d.value)}
          />
        </Field>
        <Field label="Access">
          <Dropdown
            value={SCOPES[scope]}
            selectedOptions={[scope]}
            onOptionSelect={(_, d) => setScope(d.optionValue as keyof typeof SCOPES)}
          >
            {Object.entries(SCOPES).map(([k, label]) => (
              <Option key={k} value={k}>
                {label}
              </Option>
            ))}
          </Dropdown>
        </Field>
        <Field label="Project">
          <Dropdown
            value={projectName(projectId === ALL ? null : projectId)}
            selectedOptions={[projectId]}
            onOptionSelect={(_, d) => setProjectId(d.optionValue ?? ALL)}
          >
            <Option value={ALL}>All my projects</Option>
            {(projects.data?.items ?? []).map((p) => (
              <Option key={p.id} value={p.id}>
                {p.name}
              </Option>
            ))}
          </Dropdown>
        </Field>
        <Field label="Expires after (days)">
          <Input type="number" min={1} value={days} onChange={(_, d) => setDays(d.value)} />
        </Field>
        <Button
          type="submit"
          appearance="primary"
          disabled={!name.trim() || !Number(days) || create.isPending}
        >
          Create token
        </Button>
      </form>
      {create.error && <ErrorNotice error={create.error} />}
      {create.data && (
        <MessageBar intent="success" layout="multiline">
          <MessageBarBody>
            <MessageBarTitle>Copy this token now</MessageBarTitle>
            It won’t be shown again.
            <br />
            <span className={s.mono}>{create.data.token}</span>
          </MessageBarBody>
        </MessageBar>
      )}
      {list.isLoading && <Loading />}
      {list.error && <ErrorNotice error={list.error} />}
      {revoke.error && <ErrorNotice error={revoke.error} />}
      {list.data?.length === 0 && <EmptyState title="No active tokens" />}
      {!!list.data?.length && (
        <div className={s.scroll}>
          <Table aria-label="Active tokens">
            <TableHeader>
              <TableRow>
                {["Name", "Access", "Project", "Last used", "Expires", ""].map((h) => (
                  <TableHeaderCell key={h}>{h}</TableHeaderCell>
                ))}
              </TableRow>
            </TableHeader>
            <TableBody>
              {list.data.map((t) => (
                <TableRow key={t.id}>
                  <TableCell>
                    <Text weight="semibold">{t.name}</Text>
                  </TableCell>
                  <TableCell>{SCOPES[t.scope as keyof typeof SCOPES] ?? t.scope}</TableCell>
                  <TableCell>{projectName(t.project_id)}</TableCell>
                  <TableCell>
                    {t.last_used_at ? new Date(t.last_used_at).toLocaleString() : "Never"}
                  </TableCell>
                  <TableCell>
                    {t.expires_at ? new Date(t.expires_at).toLocaleDateString() : "Never"}
                  </TableCell>
                  <TableCell>
                    <Button
                      size="small"
                      aria-label={`Revoke ${t.name}`}
                      disabled={revoke.isPending}
                      onClick={() => revoke.mutate(t.id)}
                    >
                      Revoke
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </main>
  );
}
