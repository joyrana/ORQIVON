import { makeStyles, tokens } from "@fluentui/react-components";
import type { Schemas } from "../api/client";

type Node = Schemas["TraceNode"];

const useStyles = makeStyles({
  frame: {
    overflowX: "auto",
    border: `1px solid ${tokens.colorNeutralStroke2}`,
    borderRadius: tokens.borderRadiusLarge,
    backgroundColor: tokens.colorNeutralBackground1,
  },
  box: { fill: tokens.colorNeutralBackground3, stroke: tokens.colorNeutralStrokeAccessible },
  start: { fill: tokens.colorBrandBackground2, stroke: tokens.colorBrandStroke1, strokeWidth: 2 },
  edge: { fill: "none", stroke: tokens.colorNeutralStrokeAccessible },
  name: { fill: tokens.colorNeutralForeground1, fontSize: "13px", fontWeight: 600 },
  detail: { fill: tokens.colorNeutralForeground2, fontSize: "12px" },
});

const W = 176;
const H = 48;
const GAP_X = 56;
const GAP_Y = 14;
const PAD = 16;
/** Taller columns end in "and N more"; the list under the graph has everything. */
export const COLUMN_LIMIT = 7;

const clip = (s: string, n: number) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);
const kind = (n: Node) => n.type.replace(/_/g, " ");

export type Placed = { node: Node; x: number; y: number; column: number };

/** What it comes from on the left, what it affects on the right, one column per step away. */
export function layout(start: Node, upstream: Node[], downstream: Node[]) {
  const columns = new Map<number, Node[]>([[0, [start]]]);
  for (const [nodes, side] of [
    [upstream, -1],
    [downstream, 1],
  ] as const) {
    for (const n of nodes) {
      const c = side * n.depth;
      columns.set(c, [...(columns.get(c) ?? []), n]);
    }
  }
  const order = [...columns.keys()].sort((a, b) => a - b);
  const first = order[0] ?? 0;
  const rows = Math.max(...[...columns.values()].map((c) => Math.min(c.length, COLUMN_LIMIT + 1)));
  const height = PAD * 2 + rows * H + (rows - 1) * GAP_Y;
  const placed = new Map<string, Placed>();
  const more: { x: number; y: number; count: number }[] = [];
  for (const c of order) {
    const nodes = columns.get(c) ?? [];
    const shown = nodes.length > COLUMN_LIMIT ? nodes.slice(0, COLUMN_LIMIT) : nodes;
    const count = shown.length + (nodes.length > shown.length ? 1 : 0);
    const top = (height - (count * H + (count - 1) * GAP_Y)) / 2;
    const x = PAD + (c - first) * (W + GAP_X);
    shown.forEach((node, i) =>
      placed.set(`${Math.sign(c)}${node.iri}`, { node, x, y: top + i * (H + GAP_Y), column: c }),
    );
    if (nodes.length > shown.length)
      more.push({ x, y: top + shown.length * (H + GAP_Y), count: nodes.length - shown.length });
  }
  const last = order[order.length - 1] ?? 0;
  const width = PAD * 2 + (last - first + 1) * W + (last - first) * GAP_X;
  return { placed, more, width, height };
}

export function TraceGraph({
  start,
  upstream,
  downstream,
  label,
  moreLabel,
}: {
  start: Node;
  upstream: Node[];
  downstream: Node[];
  label: string;
  moreLabel: (count: number) => string;
}) {
  const s = useStyles();
  const { placed, more, width, height } = layout(start, upstream, downstream);
  const parentOf = (p: Placed) =>
    p.node.parent === start.iri
      ? placed.get(`0${start.iri}`)
      : placed.get(`${Math.sign(p.column)}${p.node.parent}`);
  return (
    <div className={s.frame} role="region" aria-label={label} tabIndex={0}>
      <svg width={width} height={height} role="img" aria-label={label}>
        {[...placed.values()].map((p) => {
          const parent = p.column === 0 ? undefined : parentOf(p);
          if (!parent) return null;
          const [left, right] = p.column < 0 ? [p, parent] : [parent, p];
          const x1 = left.x + W;
          const [y1, y2, mid] = [left.y + H / 2, right.y + H / 2, (x1 + right.x) / 2];
          return (
            <path
              key={`e${p.column}${p.node.iri}`}
              className={s.edge}
              d={`M${x1} ${y1}C${mid} ${y1} ${mid} ${y2} ${right.x} ${y2}`}
            />
          );
        })}
        {[...placed.values()].map((p) => (
          <g key={`n${p.column}${p.node.iri}`} transform={`translate(${p.x} ${p.y})`}>
            <title>{`${p.node.key ?? kind(p.node)}: ${p.node.title ?? ""}`}</title>
            <rect className={p.column === 0 ? s.start : s.box} width={W} height={H} rx={6} />
            <text className={s.name} x={10} y={20}>
              {clip(p.node.key ?? p.node.title ?? kind(p.node), 22)}
            </text>
            <text className={s.detail} x={10} y={37}>
              {clip([kind(p.node), p.node.status?.replace(/_/g, " ")].filter(Boolean).join(" · "), 25)}
            </text>
          </g>
        ))}
        {more.map((m) => (
          <text key={`m${m.x}`} className={s.detail} x={m.x + 10} y={m.y + H / 2}>
            {moreLabel(m.count)}
          </text>
        ))}
      </svg>
    </div>
  );
}
