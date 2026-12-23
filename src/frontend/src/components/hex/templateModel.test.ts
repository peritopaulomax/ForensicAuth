import { describe, expect, it } from "vitest";
import { decodeKsy, errorLine, ksyName, newTemplate } from "./templateModel";
import { TreeModel } from "./treeModel";
import type { HexNode } from "./hexApi";

describe("texto do template", () => {
  it("começa o template novo na posição escolhida", () => {
    expect(newTemplate(0)).toContain("-fa-start: 0x0 ");
    expect(newTemplate(0x79d6)).toContain("-fa-start: 0x79D6 ");
  });

  it("acha a linha na mensagem do servidor", () => {
    expect(errorLine("linha 12: tipo desconhecido: abc")).toBe(12);
    expect(errorLine("fim do arquivo em 0x10 (linha 7)")).toBe(7);
    expect(errorLine("Sem resposta do servidor")).toBeNull();
  });

  it("nomeia o .ksy importado por título, identificador ou arquivo", () => {
    expect(ksyName('meta:\n  id: elf\n  title: "ELF (32/64-bit)" # nota\nseq: []\n', "a.ksy")).toBe("ELF (32/64-bit)");
    expect(ksyName("meta:\r\n  id: jpeg\r\n  endian: be\r\nseq:\r\n  - id: x\r\n", "a.ksy")).toBe("jpeg");
    expect(ksyName("seq:\n  - id: x\n", "meu formato.ksy")).toBe("meu formato");
    expect(decodeKsy(new Uint8Array([0xe7, 0xe3, 0x6f]))).toBe("ção");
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
