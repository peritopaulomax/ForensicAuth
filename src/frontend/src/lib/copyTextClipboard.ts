import { fetchEvidenceFileBlob } from "@/services/evidence";

/** Limite prático para não travar a UI / clipboard com dumps enormes. */
export const TEXT_CLIPBOARD_MAX_BYTES = 5 * 1024 * 1024;

const TEXT_EXTENSIONS = new Set([
  ".txt",
  ".json",
  ".csv",
  ".html",
  ".htm",
  ".md",
  ".xml",
  ".log",
  ".tsv",
]);

export function isTextualDerivative(opts: {
  file_type?: string | null;
  original_filename?: string | null;
  mime_type?: string | null;
}): boolean {
  const mime = (opts.mime_type || "").toLowerCase();
  if (
    mime.startsWith("text/") ||
    mime === "application/json" ||
    mime === "application/xml" ||
    mime === "application/javascript"
  ) {
    return true;
  }
  const name = (opts.original_filename || "").toLowerCase();
  const dot = name.lastIndexOf(".");
  if (dot >= 0 && TEXT_EXTENSIONS.has(name.slice(dot))) {
    return true;
  }
  // Derivados de documento sem MIME explícito mas com extensão textual
  const ft = (opts.file_type || "").toLowerCase();
  if (ft === "documento" && dot >= 0 && TEXT_EXTENSIONS.has(name.slice(dot))) {
    return true;
  }
  return false;
}

export async function copyEvidenceTextToClipboard(evidenceId: string): Promise<void> {
  if (!window.isSecureContext || !navigator.clipboard?.writeText) {
    throw new Error("Este navegador não permite copiar texto para a área de transferência");
  }
  const blob = await fetchEvidenceFileBlob(evidenceId);
  if (blob.size > TEXT_CLIPBOARD_MAX_BYTES) {
    throw new Error(
      `Arquivo grande demais para copiar (${Math.ceil(blob.size / (1024 * 1024))} MB). Use Exportar.`,
    );
  }
  const text = await blob.text();
  try {
    await navigator.clipboard.writeText(text);
  } catch (err) {
    const message = err instanceof Error ? err.message : "";
    if (/not focused|document is not focused/i.test(message)) {
      throw new Error("Clique na página e tente copiar o texto de novo");
    }
    throw new Error("Não foi possível copiar o texto para a área de transferência");
  }
}
