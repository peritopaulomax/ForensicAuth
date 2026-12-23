import { describe, expect, it } from "vitest";
import type { CoverageSummary } from "./hexApi";
import { coverageText } from "./HexHeader";

const WITH_OPAQUE: CoverageSummary = {
  file_size: 1000,
  bytes: { field: 400, opaque: 600, padding: 0, unreferenced: 0, unknown: 0, invalid: 0 },
  percent: { field: 40, opaque: 60, padding: 0, unreferenced: 0, unknown: 0, invalid: 0 },
  complete: true,
} as CoverageSummary;

describe("coverageText", () => {
  it("leitura completa com conteúdo opaco diz quanto não foi detalhado", () => {
    expect(coverageText(WITH_OPAQUE, { partial: false, examined_until: null, file_size: 1000 })).toBe(
      "Estrutura identificada · 60% de conteúdo não detalhado",
    );
  });

  it("só mostra Tudo identificado quando todo byte foi interpretado", () => {
    const all = { ...WITH_OPAQUE, bytes: { ...WITH_OPAQUE.bytes, field: 1000, opaque: 0 } };
    expect(coverageText(all, { partial: false, examined_until: null, file_size: 1000 })).toBe("Tudo identificado");
  });

  it("leitura parcial nunca mostra Tudo identificado e diz quanto foi examinado", () => {
    const text = coverageText(WITH_OPAQUE, { partial: true, examined_until: 250, file_size: 1000 });
    expect(text).not.toContain("Tudo identificado");
    expect(text).toBe("Leitura parcial · interpretada até o byte 250 (25% do arquivo)");
  });

  it("leitura parcial sem a medida ainda avisa", () => {
    expect(coverageText(WITH_OPAQUE, { partial: true, examined_until: null, file_size: 1000 })).toBe("Leitura parcial");
  });
});
