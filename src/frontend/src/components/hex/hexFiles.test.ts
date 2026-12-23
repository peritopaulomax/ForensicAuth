import { describe, expect, it } from "vitest";
import type { Evidence } from "@/types/api";
import { groupHexFiles, toHexFiles } from "./hexFiles";

function ev(id: string, name: string, type: string, extra: Record<string, unknown> = {}, label = ""): Evidence {
  return {
    id,
    case_id: "c",
    filename: name,
    original_filename: name,
    file_type: type,
    file_size: 1000,
    sha256: `${id}`.padEnd(64, "0"),
    extra_metadata: extra,
    evidence_label: label || undefined,
  } as unknown as Evidence;
}

const originals = [
  ev("a2", "gravacao_integra.opus", "audio", {}, "Q2"),
  ev("a1", "gravacao_alterada.opus", "audio", { questioned_group_label: "Telefone" }, "Q1"),
  ev("v1", "video.mp4", "video"),
  ev("d1", "contrato.zip", "documento"),
];
const derivatives = [ev("x1", "quadro-0-32.png", "imagem", { origin: "derived", parent_evidence_id: "a1" })];

describe("seletor de arquivos do painel", () => {
  it("agrupa por tipo na ordem do caso, com derivados e origem do derivado", () => {
    const groups = groupHexFiles(toHexFiles(originals, derivatives));
    expect(groups.map((g) => g.type)).toEqual(["imagem", "video", "audio", "documento"]);
    const image = groups[0].files[0];
    expect(image).toMatchObject({ derived: true, parent: "gravacao_alterada.opus" });
  });

  it("ordena por rótulo e mostra o grupo de questionados", () => {
    const audio = groupHexFiles(toHexFiles(originals, derivatives)).find((g) => g.type === "audio")!;
    expect(audio.files.map((f) => `${f.label}:${f.group}`)).toEqual(["Q1:Telefone", "Q2:"]);
  });

  it("busca sem acento em nome, rótulo, grupo, origem e tipo", () => {
    const files = toHexFiles(originals, derivatives);
    const ids = (q: string) => groupHexFiles(files, q).flatMap((g) => g.files.map((f) => f.id));
    expect(ids("gravação")).toEqual(["x1", "a1", "a2"]);
    expect(ids("gravacao")).toEqual(ids("gravação"));
    expect(ids("gravacao opus")).toEqual(["x1", "a1", "a2"]);
    expect(ids("integra")).toEqual(["a2"]);
    expect(ids("q2")).toEqual(["a2"]);
    expect(ids("telefone")).toEqual(["a1"]);
    expect(ids("derivado alterada")).toEqual(["x1"]);
    expect(ids("documentos")).toEqual(["d1"]);
  });

  it("evidência repetida nas duas listas aparece uma vez, como evidência", () => {
    const files = toHexFiles(originals, [originals[0]]);
    expect(files.filter((f) => f.id === "a2")).toHaveLength(1);
    expect(files.find((f) => f.id === "a2")!.derived).toBe(false);
  });
});
