/** Short exam label of a single evidence item (Q1, R1, PDF1). */

import type { Evidence } from "@/types/api";

export function evidenceItemLabel(ev: Pick<Evidence, "evidence_label" | "extra_metadata">): string {
  const fromApi = ev.evidence_label;
  if (typeof fromApi === "string" && fromApi.trim()) return fromApi.trim();
  const meta = ev.extra_metadata || {};
  const fromMeta = meta.evidence_label;
  if (typeof fromMeta === "string" && fromMeta.trim()) return fromMeta.trim();
  return "";
}

export function evidenceDisplayName(
  ev: Pick<Evidence, "original_filename" | "evidence_label" | "extra_metadata">
): string {
  const label = evidenceItemLabel(ev);
  return label ? `${label} · ${ev.original_filename}` : ev.original_filename;
}

/** Nome curto para eixos, legendas e fila: rótulo de exame, ou o arquivo se ainda não houver rótulo. */
export function evidenceChartName(
  ev: Pick<Evidence, "original_filename" | "evidence_label" | "extra_metadata">
): string {
  return evidenceItemLabel(ev) || ev.original_filename;
}

const MEDIA_SUFFIX = /\.(jpe?g|png|gif|bmp|tiff?|webp|heic|pdf|wav|mp3|m4a|flac|aac|ogg|wma|mp4|mov|m4v|mkv|avi|3gp|webm)$/i;

export function looksLikeMediaFilename(value: string): boolean {
  return MEDIA_SUFFIX.test(value.trim());
}

export function usesExamAxisLabels(labels: string[]): boolean {
  return labels.length > 0 && labels.every((label) => label.trim() && !looksLikeMediaFilename(label));
}
