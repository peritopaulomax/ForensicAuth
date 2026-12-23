/** Texto dos templates .ksy na tela. O servidor valida e aplica; aqui só se prepara o texto. */
import type { Category } from "./hexApi";
import starter from "./ksy/novo.ksy?raw";

/** Cor pela ordem do campo dentro do registro. */
export const FIELD_CATEGORIES: Category[] = ["header", "metadata", "codec", "crc", "segment", "page"];

/** Template que já funciona em qualquer arquivo, lendo a partir da posição escolhida. */
export const newTemplate = (start: number) => starter.replace("-fa-start: 0x0 ", `-fa-start: 0x${start.toString(16).toUpperCase()} `);

/** Linha citada na mensagem do servidor, como em "linha 12: tipo desconhecido". */
export function errorLine(message: string): number | null {
  const found = message.match(/\blinha (\d+)/);
  return found ? Number(found[1]) : null;
}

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
