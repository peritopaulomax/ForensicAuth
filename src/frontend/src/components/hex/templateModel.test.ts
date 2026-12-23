import { describe, expect, it } from "vitest";
import { decodeKsy, fromKsy, ksyName, readValue, recordSize, suggestType, toKsy, type TplTable } from "./templateModel";
import { TreeModel } from "./treeModel";
import type { HexNode } from "./hexApi";

const nota: TplTable = {
  start: 0x79d6,
  rep: 12,
  le: true,
  fields: [
    { id: "rotulo", ty: "str", n: 14 },
    { id: "texto", ty: "str", n: 36 },
    { id: "quando", ty: "unix", n: 4 },
    { id: "resto", ty: "bytes", n: 3 },
  ],
};

describe("tabela de template e .ksy", () => {
  it("volta igual depois de virar texto", () => {
    const text = toKsy("Nota anexada", nota);
    expect(text).toContain("id: nota_anexada");
    expect(text).toContain("-fa-start: 0x79D6");
    expect(fromKsy(text)).toEqual({ ...nota, fields: nota.fields.map((f) => ({ ...f, n: f.ty === "unix" ? 0 : f.n })) });
    expect(recordSize(nota)).toBe(14 + 36 + 4 + 3);
  });

  it("recurso fora da tabela fica só em texto", () => {
    expect(fromKsy("meta:\n  id: x\nseq:\n  - id: a\n    type: u2\n    repeat: eos\n")).toBeNull();
    expect(fromKsy("meta:\n  id: x\n  -fa-repeat: 1001\nseq:\n  - id: a\n    type: u1\n")).toBeNull();
    expect(fromKsy("meta:\n  id: x\nseq:\n  - id: a\n")).toBeNull();
  });

  it("nomeia o .ksy importado por título, identificador ou arquivo", () => {
    expect(ksyName('meta:\n  id: elf\n  title: "ELF (32/64-bit)" # nota\nseq: []\n', "a.ksy")).toBe("ELF (32/64-bit)");
    expect(ksyName("meta:\r\n  id: jpeg\r\n  endian: be\r\nseq:\r\n  - id: x\r\n", "a.ksy")).toBe("jpeg");
    expect(ksyName("seq:\n  - id: x\n", "meu formato.ksy")).toBe("meu formato");
    expect(decodeKsy(new Uint8Array([0xe7, 0xe3, 0x6f]))).toBe("ção");
  });

  it("sugere tipo pelo tamanho e pelo conteúdo", () => {
    expect(suggestType(new TextEncoder().encode("OggS"))).toBe("str");
    expect(suggestType(new Uint8Array([0, 1, 2, 3]))).toBe("u4");
    expect(suggestType(new Uint8Array([0x4f, 0x67]))).toBe("u2");
    expect(suggestType(new Uint8Array(3))).toBe("bytes");
  });

  it("lê valores com a ordem de bytes escolhida", () => {
    const d = new Uint8Array([0x38, 0x01]);
    expect(readValue("u2", d, true)).toBe("312");
    expect(readValue("u2", d, false)).toBe("14.337");
    expect(readValue("u4", d, true)).toBe("fora do arquivo");
  });
});

describe("nós de template na árvore", () => {
  const node = (id: number, parent: number | null, label: string, start: number, n: number): HexNode =>
    ({ id, parent_id: parent, label, ranges: [[start, n]], children_count: 0 }) as unknown as HexNode;

  it("vêm antes do arquivo, abertos, e saem por inteiro ao desligar", () => {
    const tree = new TreeModel("ev");
    tree.remember(node(1, null, "Arquivo", 0, 100));
    (tree as unknown as { kids: Map<number | null, { ids: number[]; total: number }> }).kids.set(null, { ids: [1], total: 1 });
    tree.setExtra([node(-1, null, "Template: T", 10, 8), node(-2, -1, "a", 10, 4), node(-3, -1, "b", 14, 4)]);
    expect(tree.flatten().map((r) => r.node?.label)).toEqual(["Template: T", "a", "b", "Arquivo"]);
    expect(tree.extraLeaves().map((n) => n.id)).toEqual([-2, -3]);
    tree.setExtra(null);
    expect(tree.flatten().map((r) => r.node?.label)).toEqual(["Arquivo"]);
    expect(tree.nodes.has(-2)).toBe(false);
  });
});
