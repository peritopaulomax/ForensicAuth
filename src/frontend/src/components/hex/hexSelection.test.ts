import { describe, expect, it } from "vitest";
import { selectionOf } from "./hexFormat";

describe("seleção de um item", () => {
  it("não inclui bytes de outros itens entre dois trechos", () => {
    expect(selectionOf([[387942, 12], [388140, 9]])).toEqual([387942, 387953]);
  });
  it("junta trechos encostados", () => {
    expect(selectionOf([[10, 5], [15, 5]])).toEqual([10, 19]);
  });
});
