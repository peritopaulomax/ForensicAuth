import { beforeEach, describe, expect, it, vi } from "vitest";
import * as hexApi from "./hexApi";
import type { HexNode } from "./hexApi";
import { TreeModel } from "./treeModel";

vi.mock("./hexApi", async (load) => ({
  ...(await load<typeof hexApi>()),
  getNodes: vi.fn(),
  getExpanded: vi.fn(),
}));

const node = (id: number, parent: number | null, label: string, kids = 0) =>
  ({ id, parent_id: parent, label, children_count: kids, ranges: [[id, 1]] }) as unknown as HexNode;

describe("árvore de XML e JSON", () => {
  beforeEach(() => {
    vi.mocked(hexApi.getNodes).mockResolvedValue({ nodes: [node(1, null, "JSON", 2)], total: 1, cursor: 0, next_cursor: null });
    vi.mocked(hexApi.getExpanded).mockResolvedValue([
      { parent: 1, nodes: [node(2, 1, "perito", 1), node(4, 1, "fim")], total: 2, cursor: 0 },
      { parent: 2, nodes: [node(3, 2, "nome")], total: 1, cursor: 0 },
    ]);
  });

  it("abre vários níveis com um pedido e recolhe até a raiz", async () => {
    const tree = new TreeModel("e");
    await tree.loadPage(null, 0);
    expect(await tree.expand(1, 300)).toBe(3);
    const rows = () => tree.flatten().map((r) => `${r.depth}:${r.node?.label}`);
    expect(rows()).toEqual(["0:JSON", "1:perito", "2:nome", "1:fim"]);
    expect(hexApi.getExpanded).toHaveBeenCalledTimes(1);
    tree.collapse();
    expect(rows()).toEqual(["0:JSON", "1:perito", "1:fim"]);
  });
});
