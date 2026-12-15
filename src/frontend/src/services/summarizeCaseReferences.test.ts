import { describe, expect, it } from "vitest";
import { summarizeCaseReferences, type CaseReferencesResponse } from "@/services/evidence";
import type { Evidence } from "@/types/api";

function stubFile(id: string): Evidence {
  return {
    id,
    case_id: "c1",
    filename: id,
    original_filename: `${id}.jpg`,
    file_type: "imagem",
    mime_type: "image/jpeg",
    file_size: 1,
    sha256: id.padEnd(64, "0"),
    uploaded_by: "u1",
    created_at: "2026-01-01T00:00:00Z",
    extra_metadata: {},
  };
}

describe("summarizeCaseReferences", () => {
  it("sums plugin and global files and groups global counts by type", () => {
    const refs: CaseReferencesResponse = {
      groups: [
        {
          technique: "prnu",
          group_label: "A",
          display_label: "PRNU - A",
          files: [stubFile("p1"), stubFile("p2")],
        },
      ],
      global_groups: [
        {
          reference_type: "imagem",
          group_label: "Cams",
          display_label: "Cams (IMAGEM)",
          files: [stubFile("g1"), stubFile("g2"), stubFile("g3")],
        },
        {
          reference_type: "audio",
          group_label: "Mics",
          display_label: "Mics (AUDIO)",
          files: [stubFile("a1")],
        },
        {
          reference_type: "imagem",
          group_label: "Outras",
          display_label: "Outras (IMAGEM)",
          files: [stubFile("g4")],
        },
      ],
    };

    expect(summarizeCaseReferences(refs)).toEqual({
      total: 7,
      globalByType: { imagem: 4, audio: 1 },
    });
  });

  it("returns zeros for empty response", () => {
    expect(summarizeCaseReferences({ groups: [], global_groups: [] })).toEqual({
      total: 0,
      globalByType: {},
    });
  });
});
