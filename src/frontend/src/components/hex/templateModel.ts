/**
 * Template em tabela (campos em sequência) e conversão para o subconjunto .ksy.
 * O servidor valida e aplica; aqui só se monta o texto e se lê o "valor lido" da tabela.
 */
import type { Category } from "./hexApi";
import { N, hx } from "./hexFormat";

export type FieldType = "u1" | "u2" | "u4" | "u8" | "s2" | "s4" | "f4" | "f8" | "unix" | "str" | "bytes";

export interface TplField {
  id: string;
  ty: FieldType;
  n: number;
}

export interface TplTable {
  start: number;
  rep: number;
  le: boolean;
  fields: TplField[];
}

export const TYPE_SIZE: Partial<Record<FieldType, number>> = { u1: 1, u2: 2, u4: 4, u8: 8, s2: 2, s4: 4, f4: 4, f8: 8, unix: 4 };

export const TYPE_NAME: Record<FieldType, string> = {
  u1: "inteiro 1 byte",
  u2: "inteiro 2 bytes",
  u4: "inteiro 4 bytes",
  u8: "inteiro 8 bytes",
  s2: "com sinal, 2 bytes",
  s4: "com sinal, 4 bytes",
  f4: "decimal 4 bytes",
  f8: "decimal 8 bytes",
  unix: "data Unix",
  str: "texto",
  bytes: "bytes",
};

/** Mesma sequência de cores do protótipo (head, tags, toc, crc, seg, page). */
export const FIELD_CATEGORIES: Category[] = ["header", "metadata", "codec", "crc", "segment", "page"];
export const FIELD_COLORS = ["--c-head", "--c-tags", "--c-toc", "--c-crc", "--c-seg", "--c-page"];

export const MAX_REPEAT = 1000;

export const fieldSize = (f: TplField) => TYPE_SIZE[f.ty] ?? f.n;
export const recordSize = (t: TplTable) => t.fields.reduce((s, f) => s + fieldSize(f), 0);

export function slug(name: string): string {
  const s = name
    .normalize("NFD")
    .replace(/[^\w ]/g, "")
    .trim()
    .replace(/ +/g, "_")
    .toLowerCase();
  return s || "template";
}

/** Texto do .ksy importado. Arquivo antigo do Windows vem em outra codificação. */
export function decodeKsy(data: Uint8Array): string {
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(data);
  } catch {
    return new TextDecoder("windows-1252").decode(data);
  }
}

/** Nome do template: título, identificador ou nome do arquivo, nesta ordem. */
export function ksyName(source: string, fileName: string): string {
  const head = source.match(/^meta:[^\n]*\n((?:[ \t]+[^\n]*\n?|\s*#[^\n]*\n?|\r?\n)*)/m)?.[1] ?? "";
  const pick = (key: string) =>
    head
      .match(new RegExp(`^[ \\t]+${key}:[ \\t]*(.+?)[ \\t\\r]*$`, "m"))?.[1]
      .replace(/\s+#.*$/, "")
      .replace(/^(["'])(.*)\1$/, "$2");
  return (pick("title") || pick("id") || fileName.replace(/\.[^.]+$/, "")).slice(0, 120);
}

export function downloadKsy(name: string, source: string) {
  const url = URL.createObjectURL(new Blob([source], { type: "application/yaml" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = `${slug(name)}.ksy`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function toKsy(name: string, t: TplTable): string {
  const lines = [
    "meta:",
    `  id: ${slug(name)}`,
    `  endian: ${t.le ? "le" : "be"}`,
    `  -fa-start: 0x${t.start.toString(16).toUpperCase()}`,
    `  -fa-repeat: ${t.rep}`,
    "seq:",
  ];
  for (const f of t.fields) {
    lines.push(`  - id: ${f.id}`);
    if (f.ty === "unix") lines.push("    type: u4", "    -fa-display: unix_time");
    else if (f.ty !== "bytes") lines.push(`    type: ${f.ty}`);
    if (!TYPE_SIZE[f.ty]) lines.push(`    size: ${f.n}`);
  }
  return lines.join("\n") + "\n";
}

const TABLE_TYPES = new Set<string>(["u1", "u2", "u4", "u8", "s2", "s4", "f4", "f8", "str"]);

/** Lê o .ksy de volta para a tabela. Fora do formato de tabela, devolve null (só texto). */
export function fromKsy(text: string): TplTable | null {
  const out: TplTable = { start: 0, rep: 1, le: true, fields: [] };
  let section: "meta" | "seq" | null = null;
  let current: (TplField & { display?: string }) | null = null;
  for (const raw of text.split("\n")) {
    if (!raw.trim() || /^\s*#/.test(raw)) continue;
    if (/^meta:\s*$/.test(raw)) {
      section = "meta";
      continue;
    }
    if (/^seq:\s*$/.test(raw)) {
      section = "seq";
      continue;
    }
    const m = raw.match(/^\s+(- )?([\w-]+):\s*(.+?)\s*$/);
    if (!m || !section) return null;
    const [, dash, key, value] = m;
    if (section === "meta") {
      if (key === "endian") out.le = value !== "be";
      else if (key === "-fa-start") out.start = Number(value);
      else if (key === "-fa-repeat") out.rep = Number(value);
      else if (!["id", "title", "license"].includes(key)) return null;
      continue;
    }
    if (dash) {
      if (key !== "id") return null;
      current = { id: value, ty: "bytes", n: 0 };
      out.fields.push(current);
      continue;
    }
    if (!current) return null;
    if (key === "type") {
      if (!TABLE_TYPES.has(value)) return null;
      current.ty = value as FieldType;
    } else if (key === "size") {
      if (!/^\d+$/.test(value)) return null;
      current.n = Number(value);
    } else if (key === "-fa-display" && value === "unix_time" && current.ty === "u4") current.ty = "unix";
    else return null;
  }
  if (!Number.isSafeInteger(out.start) || out.start < 0) return null;
  if (!Number.isInteger(out.rep) || out.rep < 1 || out.rep > MAX_REPEAT) return null;
  for (const f of out.fields) if (!fieldSize(f)) return null;
  return out;
}

/** Tipo e tamanho sugeridos para os bytes selecionados. */
export function suggestType(bytes: Uint8Array): FieldType {
  const n = bytes.length;
  if (n > 2 && bytes.every((b) => b > 31 && b < 127)) return "str";
  return ({ 1: "u1", 2: "u2", 4: "u4", 8: "u8" } as Record<number, FieldType>)[n] ?? "bytes";
}

export function readValue(ty: FieldType, data: Uint8Array | null, le: boolean): string {
  if (!data) return "…";
  const n = data.length;
  if (!n) return "fora do arquivo";
  const v = new DataView(data.buffer, data.byteOffset, n);
  const need = TYPE_SIZE[ty];
  if (need && n < need) return "fora do arquivo";
  switch (ty) {
    case "u1":
      return String(v.getUint8(0));
    case "u2":
      return N(v.getUint16(0, le));
    case "s2":
      return N(v.getInt16(0, le));
    case "u4":
      return N(v.getUint32(0, le));
    case "s4":
      return N(v.getInt32(0, le));
    case "u8":
      return v.getBigUint64(0, le).toLocaleString("pt-BR");
    case "f4":
      return v.getFloat32(0, le).toPrecision(6);
    case "f8":
      return v.getFloat64(0, le).toPrecision(8);
    case "unix":
      return `${new Date(v.getUint32(0, le) * 1000).toISOString().slice(0, 19).replace("T", " ")} UTC`;
    case "str":
      return new TextDecoder().decode(data).replace(/[\x00-\x1f]/g, "·");
    default:
      return [...data.subarray(0, 8)].map((b) => hx(b, 2)).join(" ") + (n > 8 ? " …" : "");
  }
}
