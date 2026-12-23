import {
  Badge,
  Button,
  Dropdown,
  Field,
  Input,
  Link,
  MessageBar,
  MessageBarBody,
  Option,
  Text,
  makeStyles,
  tokens,
} from "@fluentui/react-components";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useParams, useSearchParams } from "react-router-dom";
import { api, tokenStore, unwrap, type Schemas } from "../api/client";
import { EmptyState, ErrorNotice, Loading, PageHeader, StatusBadge } from "../components/common";
import { TraceGraph } from "../components/TraceGraph";
import { useI18n } from "../i18n";

const useStyles = makeStyles({
  form: {
    display: "flex",
    gap: tokens.spacingHorizontalM,
    alignItems: "flex-start",
    flexWrap: "wrap",
    marginBottom: tokens.spacingVerticalL,
  },
  submit: { marginTop: "26px" },
  section: {
    display: "flex",
    flexDirection: "column",
    gap: tokens.spacingVerticalM,
    marginBottom: tokens.spacingVerticalXXL,
  },
  columns: {
    display: "grid",
    gridTemplateColumns: "repeat(auto-fit, minmax(300px, 1fr))",
    gap: tokens.spacingHorizontalXXL,
  },
  list: {
    listStyleType: "none",
    margin: 0,
    padding: 0,
    display: "flex",
    flexDirection: "column",
    gap: tokens.spacingVerticalXS,
  },
  item: { padding: `${tokens.spacingVerticalXS} 0` },
  aside: { marginLeft: tokens.spacingHorizontalS },
});

const SHOWN = 20;
const name = (n: Schemas["ArtifactRef"]) => n.key ?? n.title ?? "–";

export function TraceabilityPage() {
  const s = useStyles();
  const { t } = useI18n();
  const { projectId = "" } = useParams();
  // In the address, so a view can be linked and Back returns to the previous artifact.
  const [search, setSearch] = useSearchParams();
  const ref = search.get("ref") ?? "";
  const [typed, setTyped] = useState(ref);
  const show = (value: string) => {
    setTyped(value);
    setSearch(value ? { ref: value } : {});
  };
  const requirements = useQuery({
    queryKey: ["project", projectId, "requirements", "for-trace"],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/projects/{project_id}/requirements", {
          params: { path: { project_id: projectId } },
        }),
      ),
  });
  const links = useQuery({
    queryKey: ["project", projectId, "trace", ref],
    enabled: !!ref,
    queryFn: async () => {
      const params = { path: { project_id: projectId }, query: { ref } };
      const [up, down] = await Promise.all([
        unwrap(api.GET("/api/v1/projects/{project_id}/knowledge/trace", { params })),
        unwrap(api.GET("/api/v1/projects/{project_id}/knowledge/impact", { params })),
      ]);
      return { up, down };
    },
  });
  const download = async () => {
    const res = await fetch(`/api/v1/projects/${projectId}/knowledge/graph.nt`, {
      headers: { Authorization: `Bearer ${tokenStore.get() ?? ""}` },
    });
    if (!res.ok) return;
    const url = URL.createObjectURL(await res.blob());
    const a = document.createElement("a");
    a.href = url;
    a.download = "graph.nt";
    a.click();
    URL.revokeObjectURL(url);
  };
  return (
    <>
      <PageHeader
        title={t("trace.title")}
        description={t("trace.description")}
        actions={<Button onClick={() => void download()}>{t("trace.export")}</Button>}
      />
      <form
        className={s.form}
        aria-label={t("trace.title")}
        onSubmit={(e) => {
          e.preventDefault();
          show(typed.trim());
        }}
      >
        <Field label={t("trace.requirement")}>
          <Dropdown
            value={requirements.data?.find((r) => r.key === ref)?.key ?? ""}
            selectedOptions={ref ? [ref] : []}
            onOptionSelect={(_, d) => show(d.optionValue ?? "")}
          >
            {(requirements.data ?? []).map((r) => (
              <Option key={r.id} value={r.key} text={r.key}>
                {`${r.key}: ${r.title}`}
              </Option>
            ))}
          </Dropdown>
        </Field>
        <Field label={t("trace.find")} hint={t("trace.findHint")}>
          <Input value={typed} onChange={(_, d) => setTyped(d.value)} />
        </Field>
        <Button type="submit" className={s.submit} disabled={!typed.trim()}>
          {t("trace.show")}
        </Button>
      </form>
      {!ref && <EmptyState title={t("trace.start")} />}
      {links.isLoading && <Loading />}
      {links.error && <ErrorNotice error={links.error} />}
      {links.data && (
        <section className={s.section} aria-labelledby="trace-h">
          <Text as="h2" id="trace-h" size={400} weight="semibold">
            {[links.data.up.start.key, links.data.up.start.title].filter(Boolean).join(": ")}
          </Text>
          <TraceGraph
            start={links.data.up.start}
            upstream={links.data.up.results}
            downstream={links.data.down.results}
            label={t("trace.graph", {
              name: name(links.data.up.start),
              up: links.data.up.count,
              down: links.data.down.count,
            })}
            moreLabel={(count) => t("trace.more", { count })}
          />
          <div className={s.columns}>
            <Links
              title={t("trace.upstream")}
              empty={t("trace.noUpstream")}
              r={links.data.up}
              onShow={show}
            />
            <Links
              title={t("trace.downstream")}
              empty={t("trace.noDownstream")}
              r={links.data.down}
              onShow={show}
            />
          </div>
        </section>
      )}
      <Gaps projectId={projectId} onShow={show} />
    </>
  );
}

function Artifact({ n, type, onShow }: { n: Schemas["ArtifactRef"]; type?: string; onShow: () => void }) {
  const s = useStyles();
  const kind = type?.replace(/_/g, " ");
  return (
    <li className={s.item}>
      <Link as="button" inline onClick={onShow}>
        {n.key ?? n.title ?? kind ?? n.iri}
      </Link>
      {n.key && n.title && <Text className={s.aside}>{n.title}</Text>}
      {kind && (n.key || n.title) && (
        <Badge className={s.aside} appearance="outline" size="small">
          {kind}
        </Badge>
      )}
      {n.status && (
        <span className={s.aside}>
          <StatusBadge status={n.status} />
        </span>
      )}
    </li>
  );
}

function Links({
  title,
  empty,
  r,
  onShow,
}: {
  title: string;
  empty: string;
  r: Schemas["TraceResult"];
  onShow: (ref: string) => void;
}) {
  const s = useStyles();
  const { t } = useI18n();
  const [all, setAll] = useState(false);
  const rows = all ? r.results : r.results.slice(0, SHOWN);
  return (
    <div>
      <Text as="h3" weight="semibold">
        {title} ({r.count})
      </Text>
      {r.count === 0 && <Text block>{empty}</Text>}
      {r.truncated && (
        <MessageBar intent="warning">
          <MessageBarBody>{t("trace.truncated", { count: r.count })}</MessageBarBody>
        </MessageBar>
      )}
      <ul className={s.list}>
        {rows.map((n) => (
          <Artifact key={n.iri} n={n} type={n.type} onShow={() => onShow(n.id ?? n.iri)} />
        ))}
      </ul>
      {!all && r.results.length > SHOWN && (
        <Button size="small" onClick={() => setAll(true)}>
          {t("trace.more", { count: r.results.length - SHOWN })}
        </Button>
      )}
    </div>
  );
}

const GAPS = [
  "requirements_without_work",
  "criteria_without_work",
  "criteria_not_verified",
  "work_without_requirement",
  "open_questions",
  "open_defects",
] as const;

function Gaps({ projectId, onShow }: { projectId: string; onShow: (ref: string) => void }) {
  const s = useStyles();
  const { t } = useI18n();
  const gaps = useQuery({
    queryKey: ["project", projectId, "gaps"],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/projects/{project_id}/knowledge/gaps", {
          params: { path: { project_id: projectId } },
        }),
      ),
  });
  if (gaps.error) return <ErrorNotice error={gaps.error} />;
  if (!gaps.data) return <Loading />;
  const found = GAPS.map((k) => ({ k, items: gaps.data[k] })).filter((g) => g.items.length);
  return (
    <section className={s.section} aria-labelledby="gaps-h">
      <Text as="h2" id="gaps-h" size={400} weight="semibold">
        {t("trace.gaps")}
      </Text>
      {found.length === 0 && <Text>{t("trace.noGaps")}</Text>}
      <div className={s.columns}>
        {found.map(({ k, items }) => (
          <div key={k}>
            <Text as="h3" weight="semibold">
              {t(`gap.${k}`)} ({items.length})
            </Text>
            <ul className={s.list}>
              {items.slice(0, SHOWN).map((n) => (
                <Artifact key={n.iri} n={n} onShow={() => onShow(n.iri)} />
              ))}
            </ul>
            {items.length > SHOWN && <Text>{t("trace.more", { count: items.length - SHOWN })}</Text>}
          </div>
        ))}
      </div>
    </section>
  );
}
