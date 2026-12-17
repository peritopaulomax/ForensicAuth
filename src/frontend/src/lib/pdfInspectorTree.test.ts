import { describe, expect, it } from "vitest";
import {
  applyTreeArrow,
  defaultOpenKeys,
  flattenVisible,
  treeChildKey,
  treeRootKey,
  type InspectorTreeNode,
} from "@/lib/pdfInspectorTree";

const tree: InspectorTreeNode[] = [
  {
    label: "Doc",
    children: [
      {
        label: "Pages",
        children: [{ label: "P1" }, { label: "P2", children: [{ label: "Font" }] }],
      },
      { label: "Trailer" },
    ],
  },
];

describe("pdfInspectorTree", () => {
  it("abre por padrão até profundidade 1, como a árvore atual", () => {
    const open = defaultOpenKeys(tree);
    expect(open.has(treeRootKey(0))).toBe(true);
    expect(open.has(treeChildKey(treeRootKey(0), tree[0].children![0], 0))).toBe(true);
    const visible = flattenVisible(tree, open).map((item) => item.node.label);
    expect(visible).toEqual(["Doc", "Pages", "P1", "P2", "Trailer"]);
  });

  it("sobe e desce só pelos nós visíveis", () => {
    const open = defaultOpenKeys(tree);
    const visible = flattenVisible(tree, open);
    const down = applyTreeArrow("ArrowDown", visible, treeRootKey(0), open);
    expect(visible.find((item) => item.key === down.activeKey)?.node.label).toBe("Pages");
    const up = applyTreeArrow("ArrowUp", visible, down.activeKey, open);
    expect(up.activeKey).toBe(treeRootKey(0));
  });

  it("direita expande e depois entra no primeiro filho; esquerda recolhe ou sobe ao pai", () => {
    const open = defaultOpenKeys(tree);
    const p2 = flattenVisible(tree, open).find((item) => item.node.label === "P2")!;
    expect(p2.open).toBe(false);

    const expanded = applyTreeArrow("ArrowRight", flattenVisible(tree, open), p2.key, open);
    expect(expanded.openKeys.has(p2.key)).toBe(true);
    expect(expanded.select).toBe(false);

    const entered = applyTreeArrow(
      "ArrowRight",
      flattenVisible(tree, expanded.openKeys),
      p2.key,
      expanded.openKeys,
    );
    expect(flattenVisible(tree, entered.openKeys).find((item) => item.key === entered.activeKey)?.node.label).toBe(
      "Font",
    );

    const toParent = applyTreeArrow(
      "ArrowLeft",
      flattenVisible(tree, entered.openKeys),
      entered.activeKey,
      entered.openKeys,
    );
    expect(toParent.activeKey).toBe(p2.key);

    const collapsed = applyTreeArrow(
      "ArrowLeft",
      flattenVisible(tree, entered.openKeys),
      p2.key,
      entered.openKeys,
    );
    expect(collapsed.openKeys.has(p2.key)).toBe(false);
    expect(flattenVisible(tree, collapsed.openKeys).some((item) => item.node.label === "Font")).toBe(false);
  });
});
