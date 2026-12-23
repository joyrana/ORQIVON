import {
  Badge,
  Button,
  Field,
  Tab,
  TabList,
  Text,
  Textarea,
  Tooltip,
  makeStyles,
  tokens,
} from "@fluentui/react-components";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, unwrap } from "../api/client";
import { useI18n } from "../i18n";
import type { MessageKey } from "../locales/en";
import { useApprovals, type Approval } from "../api/hooks";
import { EmptyState, ErrorNotice, Loading, PageHeader, StatusBadge } from "../components/common";

const useStyles = makeStyles({
  list: { display: "flex", flexDirection: "column", gap: tokens.spacingVerticalL, maxWidth: "860px" },
  card: {
    backgroundColor: tokens.colorNeutralBackground1,
    border: `1px solid ${tokens.colorNeutralStroke2}`,
    borderRadius: tokens.borderRadiusLarge,
    padding: tokens.spacingHorizontalL,
    display: "flex",
    flexDirection: "column",
    gap: tokens.spacingVerticalS,
  },
  waiting: { borderLeft: `4px solid ${tokens.colorPaletteMarigoldBorderActive}` },
  row: { display: "flex", gap: tokens.spacingHorizontalS, alignItems: "center", flexWrap: "wrap" },
  mono: { fontFamily: tokens.fontFamilyMonospace, fontSize: tokens.fontSizeBase200 },
  muted: { color: tokens.colorNeutralForeground3 },
});

const GATE: Record<string, { title: MessageKey; link: string }> = {
  architecture: { title: "gate.architecture", link: "../architecture" },
  implementation_scope: { title: "gate.implementation_scope", link: "../architecture" },
  release_staging: { title: "gate.release_staging", link: "../releases" },
  release_production: { title: "gate.release_production", link: "../releases" },
};

export function ApprovalsPage() {
  const s = useStyles();
  const { t } = useI18n();
  const { projectId = "" } = useParams();
  const [tab, setTab] = useState<"pending" | "all">("pending");
  const approvals = useApprovals(projectId, tab);
  return (
    <>
      <PageHeader title={t("approvals.title")} description={t("approvals.description")} />
      <TabList
        selectedValue={tab}
        onTabSelect={(_, d) => setTab(d.value as "pending" | "all")}
        style={{ marginBottom: 12 }}
      >
        <Tab value="pending">{t("approvals.pending")}</Tab>
        <Tab value="all">{t("approvals.history")}</Tab>
      </TabList>
      {approvals.isLoading && <Loading />}
      {approvals.error && <ErrorNotice error={approvals.error} />}
      {approvals.data?.length === 0 && (
        <EmptyState title={tab === "pending" ? t("approvals.nothing") : t("approvals.none")} />
      )}
      <div className={s.list}>
        {approvals.data?.map((a) => (
          <ApprovalCard key={a.id} a={a} projectId={projectId} />
        ))}
      </div>
    </>
  );
}

function ApprovalCard({ a, projectId }: { a: Approval; projectId: string }) {
  const s = useStyles();
  const { t } = useI18n();
  const qc = useQueryClient();
  const [comment, setComment] = useState("");
  const decide = useMutation({
    mutationFn: (decision: "approved" | "rejected" | "changes_requested") =>
      unwrap(
        api.POST("/api/v1/projects/{project_id}/approvals/{request_id}/decision", {
          params: { path: { project_id: projectId, request_id: a.id } },
          body: { decision, comment },
        }),
      ),
    // Also after an error: the request may have gone stale, or the second factor may have expired.
    onSettled: () => void qc.invalidateQueries({ queryKey: ["project", projectId] }),
  });
  const known = GATE[a.gate];
  const gate = { title: known ? t(known.title) : a.gate, link: known?.link ?? "." };
  const d = a.decision as {
    decision: string;
    comment: string;
    approver: string;
    role: string;
    at: string;
  } | null;
  return (
    <article className={a.status === "pending" ? `${s.card} ${s.waiting}` : s.card} aria-label={gate.title}>
      <div className={s.row}>
        <Text weight="semibold" size={400}>
          {gate.title}
        </Text>
        <StatusBadge status={a.status} />
        <Badge appearance="outline" size="small">
          v{a.artifact_version}
        </Badge>
        <Tooltip content={`Content hash ${a.content_hash}`} relationship="description">
          <span className={s.mono}>#{a.content_hash.slice(0, 12)}</span>
        </Tooltip>
      </div>
      <Text>{a.requested_action}</Text>
      <Text className={s.muted}>
        {t("approvals.decidedBy", { roles: a.required_roles.map((r) => r.replace(/_/g, " ")).join(" or ") })}
        {a.required_approvals > 1 &&
          ` · ${t("approvals.progress", { given: a.approvals_given, needed: a.required_approvals })}`}{" "}
        · <Link to={gate.link}>{t("approvals.review")}</Link>
      </Text>
      {d && (
        <Text>
          <strong>{d.decision.replace(/_/g, " ")}</strong> by {d.approver} ({d.role.replace(/_/g, " ")})
          {d.comment ? `: “${d.comment}”` : ""}
        </Text>
      )}
      {a.status === "pending" &&
        (a.can_decide ? (
          <>
            <Field label={t("approvals.comment")} hint={t("approvals.commentHint")}>
              <Textarea value={comment} onChange={(_, v) => setComment(v.value)} resize="vertical" />
            </Field>
            <div className={s.row}>
              {!a.mfa_required && (
                <Button
                  appearance="primary"
                  disabled={decide.isPending}
                  onClick={() => decide.mutate("approved")}
                >
                  {t("approvals.approve", { version: a.artifact_version })}
                </Button>
              )}
              {a.gate === "architecture" && (
                <Button
                  disabled={decide.isPending || !comment.trim()}
                  onClick={() => decide.mutate("changes_requested")}
                >
                  {t("approvals.changes")}
                </Button>
              )}
              <Button
                disabled={decide.isPending || !comment.trim()}
                onClick={() => decide.mutate("rejected")}
              >
                {t("approvals.reject")}
              </Button>
            </div>
            {a.mfa_required && <StepUp />}
            {decide.error && <ErrorNotice error={decide.error} />}
          </>
        ) : (
          <Text className={s.muted}>{t("approvals.cannot", { reason: a.cannot_decide_reason ?? "" })}</Text>
        ))}
    </article>
  );
}

/** Approving this gate needs a recent second factor, which only the identity provider can check. */
function StepUp() {
  const s = useStyles();
  const providers = useQuery({
    queryKey: ["sign-in-providers"],
    queryFn: () => unwrap(api.GET("/api/v1/auth/providers")),
  });
  if (!providers.data) return null;
  const back = encodeURIComponent(window.location.pathname);
  return (
    <>
      <Text>
        {providers.data.providers.length
          ? "To approve, confirm it’s you with your second factor. You’ll come back to this page."
          : "Approving needs multi-factor authentication, but single sign-on isn’t set up. Ask an administrator."}
      </Text>
      <div className={s.row}>
        {providers.data.providers.map((p) => (
          <Button
            key={p.name}
            as="a"
            appearance="primary"
            href={`${p.login_url}?step_up=true&return_to=${back}`}
          >
            Confirm with {p.display_name}
          </Button>
        ))}
      </div>
    </>
  );
}
