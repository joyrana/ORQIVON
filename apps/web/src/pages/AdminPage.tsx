import {
  Badge,
  Button,
  Dropdown,
  Field,
  Input,
  Option,
  Tab,
  TabList,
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
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { api, unwrap, type Schemas } from "../api/client";
import { useAuth } from "../auth";
import { EmptyState, ErrorNotice, Loading, PageHeader } from "../components/common";

const useStyles = makeStyles({
  page: {
    width: "100%",
    maxWidth: "1200px",
    margin: "0 auto",
    boxSizing: "border-box",
    padding: `${tokens.spacingVerticalXL} 16px`,
    display: "flex",
    flexDirection: "column",
    gap: tokens.spacingVerticalL,
  },
  section: { display: "flex", flexDirection: "column", gap: tokens.spacingVerticalM },
  form: { display: "flex", gap: tokens.spacingHorizontalM, alignItems: "flex-end", flexWrap: "wrap" },
  row: { display: "flex", gap: tokens.spacingHorizontalS, alignItems: "center", flexWrap: "wrap" },
  scroll: { overflowX: "auto" },
  mono: {
    fontFamily: tokens.fontFamilyMonospace,
    fontSize: tokens.fontSizeBase200,
    wordBreak: "break-word",
  },
  card: {
    backgroundColor: tokens.colorNeutralBackground1,
    border: `1px solid ${tokens.colorNeutralStroke2}`,
    borderRadius: tokens.borderRadiusLarge,
    padding: tokens.spacingHorizontalL,
    display: "flex",
    flexDirection: "column",
    gap: tokens.spacingVerticalM,
  },
});

const PAGE = 50;
const words = (s: string) => s.replace(/_/g, " ");
const when = (s: string | null) => (s ? new Date(s).toLocaleString() : "Never");

type TabName = "people" | "tokens" | "audit" | "roles";

export function AdminPage() {
  const s = useStyles();
  const { me } = useAuth();
  const [tab, setTab] = useState<TabName>("people");
  if (!me?.is_admin) {
    return (
      <main id="main" className={s.page}>
        <EmptyState title="This page is for administrators" />
      </main>
    );
  }
  return (
    <main id="main" className={s.page}>
      <PageHeader
        title="Administration"
        description="Everything you change here is recorded in the audit trail."
      />
      <TabList selectedValue={tab} onTabSelect={(_, d) => setTab(d.value as TabName)}>
        <Tab value="people">People</Tab>
        <Tab value="tokens">API tokens</Tab>
        <Tab value="audit">Audit trail</Tab>
        <Tab value="roles">Roles and approvals</Tab>
      </TabList>
      {tab === "people" && <People />}
      {tab === "tokens" && <Tokens />}
      {tab === "audit" && <Audit />}
      {tab === "roles" && <Roles />}
    </main>
  );
}

function Grid({ label, head, children }: { label: string; head: string[]; children: ReactNode }) {
  const s = useStyles();
  return (
    <div className={s.scroll} role="region" aria-label={label} tabIndex={0}>
      <Table aria-label={label}>
        <TableHeader>
          <TableRow>
            {head.map((h) => (
              <TableHeaderCell key={h}>{h}</TableHeaderCell>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>{children}</TableBody>
      </Table>
    </div>
  );
}

function Pager({ offset, total, onMove }: { offset: number; total: number; onMove: (o: number) => void }) {
  const s = useStyles();
  if (total <= PAGE) return null;
  return (
    <div className={s.row}>
      <Button size="small" disabled={offset === 0} onClick={() => onMove(offset - PAGE)}>
        Previous
      </Button>
      <Text>
        {offset + 1}–{Math.min(offset + PAGE, total)} of {total}
      </Text>
      <Button size="small" disabled={offset + PAGE >= total} onClick={() => onMove(offset + PAGE)}>
        Next
      </Button>
    </div>
  );
}

const FILTERS = {
  all: "Everyone",
  active: "Active",
  inactive: "Deactivated",
  admins: "Administrators",
} as const;
type Filter = keyof typeof FILTERS;

function People() {
  const s = useStyles();
  const [q, setQ] = useState("");
  const [status, setStatus] = useState<Filter>("all");
  const [offset, setOffset] = useState(0);
  const [open, setOpen] = useState<string | null>(null);
  const users = useQuery({
    queryKey: ["admin", "users", q, status, offset],
    queryFn: () =>
      unwrap(api.GET("/api/v1/admin/users", { params: { query: { q, status, offset, limit: PAGE } } })),
    placeholderData: (previous) => previous,
  });
  return (
    <section className={s.section} aria-label="People">
      <div className={s.form}>
        <Field label="Find a person">
          <Input
            type="search"
            value={q}
            placeholder="Name or email"
            onChange={(_, d) => {
              setQ(d.value);
              setOffset(0);
            }}
          />
        </Field>
        <Field label="Show">
          <Dropdown
            value={FILTERS[status]}
            selectedOptions={[status]}
            onOptionSelect={(_, d) => {
              setStatus((d.optionValue ?? "all") as Filter);
              setOffset(0);
            }}
          >
            {Object.entries(FILTERS).map(([k, label]) => (
              <Option key={k} value={k}>
                {label}
              </Option>
            ))}
          </Dropdown>
        </Field>
      </div>
      {open && <Person key={open} id={open} onClose={() => setOpen(null)} />}
      {users.isLoading && <Loading />}
      {users.error && <ErrorNotice error={users.error} />}
      {users.data?.total === 0 && <EmptyState title="No one matches" />}
      {!!users.data?.items.length && (
        <Grid label="People in this workspace" head={["Name", "Email", "Status", "Projects", "Actions"]}>
          {users.data.items.map((u) => (
            <TableRow key={u.id}>
              <TableCell>
                <Text weight="semibold">{u.display_name}</Text>
              </TableCell>
              <TableCell>{u.email}</TableCell>
              <TableCell>
                <UserBadges u={u} />
              </TableCell>
              <TableCell>{u.projects}</TableCell>
              <TableCell>
                <Button size="small" aria-label={`Manage ${u.display_name}`} onClick={() => setOpen(u.id)}>
                  Manage
                </Button>
              </TableCell>
            </TableRow>
          ))}
        </Grid>
      )}
      <Pager offset={offset} total={users.data?.total ?? 0} onMove={setOffset} />
    </section>
  );
}

function UserBadges({ u }: { u: Schemas["AdminUser"] }) {
  const s = useStyles();
  return (
    <span className={s.row}>
      <Badge appearance="tint" color={u.is_active ? "success" : "subtle"}>
        {u.is_active ? "active" : "deactivated"}
      </Badge>
      {u.is_admin && (
        <Badge appearance="tint" color="brand">
          administrator
        </Badge>
      )}
      {u.scim_managed && <Badge appearance="outline">from directory</Badge>}
    </span>
  );
}

function Person({ id, onClose }: { id: string; onClose: () => void }) {
  const s = useStyles();
  const qc = useQueryClient();
  const { me } = useAuth();
  const path = { user_id: id };
  const user = useQuery({
    queryKey: ["admin", "user", id],
    queryFn: () => unwrap(api.GET("/api/v1/admin/users/{user_id}", { params: { path } })),
  });
  const providers = useQuery({
    queryKey: ["sign-in-providers"],
    queryFn: () => unwrap(api.GET("/api/v1/auth/providers")),
  });
  const [provider, setProvider] = useState("");
  const [subject, setSubject] = useState("");
  const done = { onSuccess: () => void qc.invalidateQueries({ queryKey: ["admin"] }) };
  const change = useMutation({
    mutationFn: (body: Schemas["UserChange"]) =>
      unwrap(api.PATCH("/api/v1/admin/users/{user_id}", { params: { path }, body })),
    ...done,
  });
  const revoke = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/admin/users/{user_id}/revoke-access", { params: { path } })),
    ...done,
  });
  const link = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/admin/users/{user_id}/identities", {
          params: { path },
          body: { provider, subject },
        }),
      ),
    onSuccess: () => {
      setSubject("");
      done.onSuccess();
    },
  });
  const unlink = useMutation({
    mutationFn: (identity_id: string) =>
      unwrap(
        api.DELETE("/api/v1/admin/users/{user_id}/identities/{identity_id}", {
          params: { path: { ...path, identity_id } },
        }),
      ),
    ...done,
  });
  if (user.error) return <ErrorNotice error={user.error} />;
  if (!user.data) return <Loading />;
  const u = user.data;
  const self = u.id === me?.id;
  const busy = change.isPending || revoke.isPending || link.isPending || unlink.isPending;
  const error = change.error ?? revoke.error ?? link.error ?? unlink.error;
  return (
    <article className={s.card} aria-label={u.display_name}>
      <div className={s.row}>
        <Text as="h2" size={500} weight="semibold">
          {u.display_name}
        </Text>
        <UserBadges u={u} />
      </div>
      <Text>
        {u.email} · {u.active_sessions} active {u.active_sessions === 1 ? "session" : "sessions"} ·{" "}
        {u.active_tokens} API {u.active_tokens === 1 ? "token" : "tokens"}
      </Text>
      <Text>
        {u.memberships.length
          ? `Roles: ${u.memberships.map((m) => `${words(m.role)} in ${m.project_name}`).join(", ")}`
          : "Not a member of any project."}
      </Text>
      {u.identities.map((i) => (
        <div key={i.id} className={s.row}>
          <Text>
            Signs in with {i.provider} as <span className={s.mono}>{i.subject}</span>
          </Text>
          <Button
            size="small"
            disabled={busy}
            aria-label={`Unlink ${i.provider}`}
            onClick={() => unlink.mutate(i.id)}
          >
            Unlink
          </Button>
        </div>
      ))}
      {!!providers.data?.providers.length && (
        <form
          className={s.form}
          aria-label="Link a single sign-on account"
          onSubmit={(e) => {
            e.preventDefault();
            link.mutate();
          }}
        >
          <Field label="Single sign-on provider">
            <Dropdown
              value={providers.data.providers.find((p) => p.name === provider)?.display_name ?? ""}
              selectedOptions={provider ? [provider] : []}
              onOptionSelect={(_, d) => setProvider(d.optionValue ?? "")}
            >
              {providers.data.providers.map((p) => (
                <Option key={p.name} value={p.name}>
                  {p.display_name}
                </Option>
              ))}
            </Dropdown>
          </Field>
          <Field label="Identifier there (subject or NameID)">
            <Input value={subject} onChange={(_, d) => setSubject(d.value)} />
          </Field>
          <Button type="submit" disabled={!provider || !subject.trim() || busy}>
            Link account
          </Button>
        </form>
      )}
      {error && <ErrorNotice error={error} />}
      {self && <Text>This is you. Another administrator has to change your access.</Text>}
      <div className={s.row}>
        <Button disabled={busy || self} onClick={() => change.mutate({ is_active: !u.is_active })}>
          {u.is_active ? "Deactivate" : "Activate"}
        </Button>
        <Button disabled={busy || self} onClick={() => change.mutate({ is_admin: !u.is_admin })}>
          {u.is_admin ? "Remove administrator" : "Make administrator"}
        </Button>
        <Button disabled={busy || u.active_sessions + u.active_tokens === 0} onClick={() => revoke.mutate()}>
          End all sessions and tokens
        </Button>
        <Button appearance="subtle" onClick={onClose}>
          Close
        </Button>
      </div>
    </article>
  );
}

function Tokens() {
  const qc = useQueryClient();
  const s = useStyles();
  const [offset, setOffset] = useState(0);
  const list = useQuery({
    queryKey: ["admin", "tokens", offset],
    queryFn: () => unwrap(api.GET("/api/v1/admin/tokens", { params: { query: { offset, limit: PAGE } } })),
  });
  const revoke = useMutation({
    mutationFn: (id: string) =>
      unwrap(api.DELETE("/api/v1/admin/tokens/{token_id}", { params: { path: { token_id: id } } })),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["admin"] }),
  });
  return (
    <section className={s.section} aria-label="API tokens">
      {list.isLoading && <Loading />}
      {list.error && <ErrorNotice error={list.error} />}
      {revoke.error && <ErrorNotice error={revoke.error} />}
      {list.data?.total === 0 && <EmptyState title="No one has an active API token" />}
      {!!list.data?.items.length && (
        <Grid label="Active API tokens" head={["Owner", "Name", "Access", "Last used", "Expires", "Actions"]}>
          {list.data.items.map((t) => (
            <TableRow key={t.id}>
              <TableCell>{t.owner_email}</TableCell>
              <TableCell>{t.name}</TableCell>
              <TableCell>
                {t.scope}
                {t.project_id ? ", one project" : ""}
              </TableCell>
              <TableCell>{when(t.last_used_at)}</TableCell>
              <TableCell>{when(t.expires_at)}</TableCell>
              <TableCell>
                <Button
                  size="small"
                  aria-label={`Revoke ${t.name} of ${t.owner_email}`}
                  disabled={revoke.isPending}
                  onClick={() => revoke.mutate(t.id)}
                >
                  Revoke
                </Button>
              </TableCell>
            </TableRow>
          ))}
        </Grid>
      )}
      <Pager offset={offset} total={list.data?.total ?? 0} onMove={setOffset} />
    </section>
  );
}

function Audit() {
  const s = useStyles();
  const [draft, setDraft] = useState({ action: "", actor: "" });
  const [filter, setFilter] = useState(draft);
  const log = useInfiniteQuery({
    queryKey: ["admin", "audit", filter],
    initialPageParam: undefined as number | undefined,
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/api/v1/admin/audit", {
          params: { query: { ...filter, limit: PAGE, ...(pageParam ? { before: pageParam } : {}) } },
        }),
      ),
    getNextPageParam: (last) => (last.length === PAGE ? last[last.length - 1]?.id : undefined),
  });
  const rows = log.data?.pages.flat() ?? [];
  return (
    <section className={s.section} aria-label="Audit trail">
      <form
        className={s.form}
        aria-label="Filter the audit trail"
        onSubmit={(e) => {
          e.preventDefault();
          setFilter(draft);
        }}
      >
        <Field label="Action starts with">
          <Input
            value={draft.action}
            placeholder="approval."
            onChange={(_, d) => setDraft((v) => ({ ...v, action: d.value }))}
          />
        </Field>
        <Field label="Done by (email)">
          <Input value={draft.actor} onChange={(_, d) => setDraft((v) => ({ ...v, actor: d.value }))} />
        </Field>
        <Button type="submit">Filter</Button>
      </form>
      {log.isLoading && <Loading />}
      {log.error && <ErrorNotice error={log.error} />}
      {log.data && rows.length === 0 && <EmptyState title="Nothing matches" />}
      {rows.length > 0 && (
        <Grid label="Audit events, newest first" head={["When", "Who", "Action", "On", "Details"]}>
          {rows.map((e) => (
            <TableRow key={e.id}>
              <TableCell>{when(e.ts)}</TableCell>
              <TableCell>{e.actor_email ?? e.actor_type}</TableCell>
              <TableCell>{e.action}</TableCell>
              <TableCell>{e.target_type ? words(e.target_type) : ""}</TableCell>
              <TableCell>
                <span className={s.mono}>{JSON.stringify(e.details)}</span>
              </TableCell>
            </TableRow>
          ))}
        </Grid>
      )}
      {log.hasNextPage && (
        <div>
          <Button disabled={log.isFetchingNextPage} onClick={() => void log.fetchNextPage()}>
            Show older events
          </Button>
        </div>
      )}
    </section>
  );
}

const GATES: Record<string, string> = {
  architecture: "Architecture proposal",
  implementation_scope: "Implementation scope",
  release_staging: "Release to staging",
  release_production: "Release to production",
};

function Roles() {
  const s = useStyles();
  const policy = useQuery({
    queryKey: ["access-policy"],
    queryFn: () => unwrap(api.GET("/api/v1/access-policy")),
  });
  if (policy.error) return <ErrorNotice error={policy.error} />;
  if (!policy.data) return <Loading />;
  const title = (name: string) => policy.data.roles.find((r) => r.name === name)?.title ?? words(name);
  return (
    <section className={s.section} aria-label="Roles and approvals">
      <Text>
        Roles and approval rules come from the server’s policy file, so changes to them can be reviewed.
      </Text>
      <Grid label="Who approves what" head={["Approval", "Decided by", "Approvals needed"]}>
        {policy.data.gates.map((g) => (
          <TableRow key={g.gate}>
            <TableCell>{GATES[g.gate] ?? words(g.gate)}</TableCell>
            <TableCell>{g.roles.map(title).join(" or ")}</TableCell>
            <TableCell>{g.approvals}</TableCell>
          </TableRow>
        ))}
      </Grid>
      <Grid label="Roles" head={["Role", "Can do, besides reading the project"]}>
        {policy.data.roles.map((r) => (
          <TableRow key={r.name}>
            <TableCell>
              <Text weight="semibold">{r.title}</Text>{" "}
              {!r.built_in && <Badge appearance="outline">custom</Badge>}
            </TableCell>
            <TableCell>
              {r.permissions
                .filter((p) => !p.endsWith(".read") || p === "audit.read")
                .map((p) => words(p.split(".").reverse().join(" ")))
                .join(", ") || "Nothing else"}
            </TableCell>
          </TableRow>
        ))}
      </Grid>
    </section>
  );
}
