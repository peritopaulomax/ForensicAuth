import { describe, expect, it } from "vitest";
import { buildSegments, segmentAt } from "./segments";

describe("trechos de campos sobrepostos", () => {
  it("vale o menor campo, e o maior continua valendo em volta dele", () => {
    const s = buildSegments([
      { ranges: [[0, 100]], value: "segmento" },
      { ranges: [[10, 20]], value: "secao" },
      { ranges: [[12, 4]], value: "campo" },
      { ranges: [[200, 1]], value: "longe" },
    ]);
    const at = (o: number) => segmentAt(s, o);
    expect([0, 9, 10, 12, 15, 16, 29, 30, 99, 100, 199, 200, 201].map(at)).toEqual([
      "segmento", "segmento", "secao", "campo", "campo", "secao", "secao", "segmento", "segmento", null, null, "longe", null,
    ]);
  });

  it("no empate vale o primeiro, e sem campos não há dono", () => {
    const s = buildSegments([
      { ranges: [[5, 1]], value: "bit_a" },
      { ranges: [[5, 1]], value: "bit_b" },
      { ranges: [[8, 0]], value: "vazio" },
    ]);
    expect(segmentAt(s, 5)).toBe("bit_a");
    expect(segmentAt(s, 8)).toBeNull();
    expect(segmentAt(buildSegments([]), 0)).toBeNull();
  });
});
