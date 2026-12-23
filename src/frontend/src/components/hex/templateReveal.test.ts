import { describe, expect, it } from "vitest";
import type { HexNode } from "./hexApi";
import { firstField } from "./useHexTemplates";

const node = (id: number, parent: number | null, start: number, length = 4): HexNode =>
  ({ id, parent_id: parent, label: `n${id}`, ranges: [[start, length]], children_count: 0 }) as unknown as HexNode;

describe("firstField", () => {
  it("escolhe o campo folha que começa primeiro, não a raiz", () => {
    const nodes = [node(-1, null, 100, 64), node(-2, -1, 120), node(-3, -1, 104), node(-4, -2, 130)];
    expect(firstField(nodes)?.id).toBe(-3);
  });

  it("sem campos, cai na raiz", () => {
    expect(firstField([node(-1, null, 50, 10)])?.id).toBe(-1);
    expect(firstField([])).toBeNull();
  });
});
