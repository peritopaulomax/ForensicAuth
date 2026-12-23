import { describe, expect, it } from "vitest";
import {
  evidenceChartName,
  evidenceDisplayName,
  evidenceItemLabel,
  usesExamAxisLabels,
} from "@/lib/evidenceLabel";

describe("evidenceItemLabel", () => {
  it("prefere o campo da API", () => {
    expect(
      evidenceItemLabel({
        evidence_label: "Q1",
        extra_metadata: { evidence_label: "PDF1" },
      })
    ).toBe("Q1");
  });

  it("cai no extra_metadata quando a API nao envia o campo", () => {
    expect(
      evidenceItemLabel({
        extra_metadata: { evidence_label: "R2" },
      })
    ).toBe("R2");
  });

  it("monta o nome de exibicao com rotulo e arquivo original", () => {
    expect(
      evidenceDisplayName({
        original_filename: "CCCCCCCCCCCCC.pdf",
        evidence_label: "PDF1",
        extra_metadata: {},
      })
    ).toBe("PDF1 · CCCCCCCCCCCCC.pdf");
  });

  it("usa o rotulo como nome de grafico e cai no arquivo se nao houver rotulo", () => {
    expect(
      evidenceChartName({
        original_filename: "longo.pdf",
        evidence_label: "Q1",
        extra_metadata: {},
      })
    ).toBe("Q1");
    expect(
      evidenceChartName({
        original_filename: "longo.pdf",
        extra_metadata: {},
      })
    ).toBe("longo.pdf");
  });

  it("reconhece eixos de exame quando nenhum rotulo parece nome de arquivo", () => {
    expect(usesExamAxisLabels(["Q1", "R2"])).toBe(true);
    expect(usesExamAxisLabels(["Q1", "foto.jpg"])).toBe(false);
  });
});
