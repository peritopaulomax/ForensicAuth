import { describe, expect, it } from "vitest";
import type { Evidence } from "@/types/api";
import {
  artifactDisplayTitle,
  filterDerivatives,
  groupDerivativesByJob,
} from "@/lib/derivativeJobs";

function evidence(partial: Partial<Evidence> & Pick<Evidence, "id" | "original_filename">): Evidence {
  return {
    case_id: "case-1",
    filename: partial.id,
    file_size: 100,
    file_type: "imagem",
    mime_type: "image/png",
    sha256: "abc",
    extra_metadata: {},
    uploaded_by: "user-1",
    created_at: "2026-12-01T10:00:00Z",
    ...partial,
  };
}

describe("groupDerivativesByJob", () => {
  it("keeps mixed artifact types from the same job in one panel, newest job first", () => {
    const parent = evidence({
      id: "parent-1",
      original_filename: "foto_questionada.jpg",
      file_type: "imagem",
    });
    const olderImage = evidence({
      id: "d1",
      original_filename: "ela_foto_questionada.png",
      created_at: "2026-12-01T10:00:00Z",
      extra_metadata: {
        source_job_id: "job-old",
        derivation_group_id: "job-old",
        technique: "ela",
        procedure_summary: "ELA · RGB · Q90",
        parent_evidence_id: "parent-1",
        artifact_role: "heatmap",
        artifact_filename: "heatmap.png",
      },
    });
    const newerImage = evidence({
      id: "d2",
      original_filename: "scores_overlay.png",
      created_at: "2026-12-02T12:00:00Z",
      extra_metadata: {
        source_job_id: "job-new",
        derivation_group_id: "job-new",
        technique: "synthetic_image_detection",
        procedure_summary: "Detecção de imagens sintéticas — visual",
        parent_evidence_id: "parent-1",
        parent_evidence_ids: ["parent-1"],
        artifact_role: "overlay",
        artifact_filename: "overlay.png",
        derivation_outputs: { score: 0.91, inference_device: "cuda" },
        provenance: { operation: { job_completed_at: "2026-12-02T12:05:00Z" } },
      },
    });
    const newerJson = evidence({
      id: "d3",
      original_filename: "scores.json",
      file_type: "documento",
      mime_type: "application/json",
      created_at: "2026-12-02T12:00:00Z",
      extra_metadata: {
        source_job_id: "job-new",
        derivation_group_id: "job-new",
        technique: "synthetic_image_detection",
        procedure_summary: "Detecção de imagens sintéticas — escores dos modelos",
        parent_evidence_ids: ["parent-1"],
        artifact_role: "scores",
        artifact_filename: "model_scores.json",
      },
    });

    const lookup = new Map<string, Evidence>([
      [parent.id, parent],
      [olderImage.id, olderImage],
      [newerImage.id, newerImage],
      [newerJson.id, newerJson],
    ]);
    const groups = groupDerivativesByJob([olderImage, newerImage, newerJson], lookup);

    expect(groups.map((group) => group.id)).toEqual(["job-new", "job-old"]);
    expect(groups[0].items).toHaveLength(2);
    expect(groups[0].techniqueLabel).toBe("Detecção de Imagens Sintéticas");
    expect(groups[0].parentNames).toEqual(["foto_questionada.jpg"]);
    expect(groups[0].headline).toEqual(["Escore 0.91", "Dispositivo cuda"]);
    expect(groups[0].completedAt).toBe("2026-12-02T12:05:00Z");
  });

  it("names a hexadecimal job after the reading, not after its first derivative", () => {
    const item = (id: string, summary: string) =>
      evidence({
        id,
        original_filename: `${id}.csv`,
        extra_metadata: {
          source_job_id: "job-hex",
          technique: "hex_inspector",
          procedure_summary: summary,
          parameters: { reader_version: "2.7.0" },
        },
      });
    const one = groupDerivativesByJob([item("a", "Painel hexadecimal · Achados · 2")], new Map());
    expect(one[0].procedure).toBe("Painel hexadecimal · Achados · 2");
    const both = groupDerivativesByJob([item("a", "Achados"), item("b", "Estrutura")], new Map());
    expect(both).toHaveLength(1);
    expect(both[0].procedure).toBe("Leitura hexadecimal · leitor 2.7.0");
  });

  it("filters by technique, parent and search text", () => {
    const ela = evidence({
      id: "d1",
      original_filename: "ela.png",
      extra_metadata: {
        technique: "ela",
        procedure_summary: "ELA · RGB",
        parent_evidence_id: "parent-1",
      },
    });
    const prnu = evidence({
      id: "d2",
      original_filename: "prnu.png",
      extra_metadata: {
        technique: "prnu",
        procedure_summary: "PRNU correlacao",
        parent_evidence_id: "parent-2",
      },
    });
    const lookup = new Map<string, Evidence>([
      ["parent-1", evidence({ id: "parent-1", original_filename: "a.jpg" })],
      ["parent-2", evidence({ id: "parent-2", original_filename: "b.jpg" })],
    ]);

    const filtered = filterDerivatives(
      [ela, prnu],
      { query: "prnu", techniqueId: "prnu", parentId: "parent-2", fileType: "imagem" },
      lookup,
    );
    expect(filtered.map((item) => item.id)).toEqual(["d2"]);
  });

  it("uses a readable artifact title instead of the custody filename", () => {
    const item = evidence({
      id: "d1",
      original_filename: "ela_rgb_q90_foto.png",
      extra_metadata: { artifact_role: "heatmap", artifact_filename: "heatmap.png" },
    });
    expect(artifactDisplayTitle(item)).toBe("Mapa · heatmap.png");
  });
});
