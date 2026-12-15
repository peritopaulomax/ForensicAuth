import { fetchEvidenceFileBlob } from "@/services/evidence";

async function blobToPng(blob: Blob): Promise<Blob> {
  if (blob.type === "image/png") return blob;
  const bitmap = await createImageBitmap(blob);
  const canvas = document.createElement("canvas");
  canvas.width = bitmap.width;
  canvas.height = bitmap.height;
  const context = canvas.getContext("2d");
  if (!context) {
    bitmap.close();
    throw new Error("Não foi possível preparar a imagem para cópia");
  }
  context.drawImage(bitmap, 0, 0);
  bitmap.close();
  const png = await new Promise<Blob | null>((resolve) => {
    canvas.toBlob(resolve, "image/png");
  });
  if (!png) throw new Error("Não foi possível converter a imagem para PNG");
  return png;
}

export async function copyEvidenceImageToClipboard(evidenceId: string): Promise<void> {
  if (!window.isSecureContext || !navigator.clipboard?.write || typeof ClipboardItem === "undefined") {
    throw new Error("Este navegador não permite copiar imagem para a área de transferência");
  }
  const blob = await fetchEvidenceFileBlob(evidenceId);
  if (!blob.type.startsWith("image/") && blob.type !== "application/octet-stream") {
    throw new Error("Este derivado não é uma imagem");
  }
  const png = await blobToPng(blob.type ? blob : new Blob([blob], { type: "image/png" }));
  try {
    await navigator.clipboard.write([new ClipboardItem({ "image/png": png })]);
  } catch (err) {
    const message = err instanceof Error ? err.message : "";
    if (/not focused|document is not focused/i.test(message)) {
      throw new Error("Clique na página e tente copiar a imagem de novo");
    }
    throw new Error("Não foi possível copiar a imagem para a área de transferência");
  }
}
