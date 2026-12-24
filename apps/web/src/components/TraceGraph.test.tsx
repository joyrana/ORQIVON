import { COLUMN_LIMIT, layout } from "./TraceGraph";

const node = (iri: string, depth: number, parent: string | null = "s") => ({
  iri,
  depth,
  parent,
  type: "requirement",
  id: iri,
  key: iri,
  title: iri,
  status: null,
  via: [],
});

it("puts sources left and affected artifacts right, one column per step", () => {
  const { placed } = layout(
    node("s", 0, null),
    [node("doc", 1)],
    [node("story", 1), node("test", 2, "story")],
  );
  const x = (k: string) => placed.get(k)?.x ?? NaN;
  expect(x("-1doc")).toBeLessThan(x("0s"));
  expect(x("0s")).toBeLessThan(x("1story"));
  expect(x("1story")).toBeLessThan(x("1test"));
});

it("caps a long column and counts the rest", () => {
  const many = Array.from({ length: COLUMN_LIMIT + 5 }, (_, i) => node(`n${i}`, 1));
  const { placed, more } = layout(node("s", 0, null), [], many);
  expect(placed.size).toBe(COLUMN_LIMIT + 1);
  expect(more).toEqual([expect.objectContaining({ count: 5 })]);
});
