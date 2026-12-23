import { usesExamAxisLabels } from "@/lib/evidenceLabel";
import type { JpegComparePayload } from "@/utils/jpegStructureCompare";
import type { JpegStructureMatrixPayload } from "@/utils/jpegStructureMatrix";

export interface MatrixLegendEntry {
  alias: string;
  label: string;
  role: "reference" | "questioned";
  evidence_id?: string;
}

export interface MatrixDisplayLabels {
  rowAliases: string[];
  colAliases: string[];
  legend: MatrixLegendEntry[];
}

function aliasFor(role: "reference" | "questioned", index: number): string {
  const prefix = role === "reference" ? "R" : "Q";
  return `${prefix}${index + 1}`;
}

function displayAlias(labels: string[], role: "reference" | "questioned", index: number): string {
  if (usesExamAxisLabels(labels)) {
    return labels[index]?.trim() || aliasFor(role, index);
  }
  return aliasFor(role, index);
}

function legendName(labels: string[], filenames: string[] | undefined, index: number, fallback: string): string {
  if (usesExamAxisLabels(labels)) {
    const fromFile = filenames?.[index]?.trim();
    if (fromFile) return fromFile;
  }
  return labels[index] || fallback;
}

export function buildMatrixDisplayLabels(data: JpegStructureMatrixPayload): MatrixDisplayLabels {
  const matrix = data.matrix;
  if (!matrix) {
    return { rowAliases: [], colAliases: [], legend: [] };
  }

  const legend: MatrixLegendEntry[] = [];
  const rowAliases: string[] = [];
  const colAliases: string[] = [];
  const rowFilenames = matrix.row_filenames;
  const colFilenames = matrix.col_filenames;

  if (data.mode === "with_reference") {
    matrix.row_labels.forEach((label, i) => {
      const row = matrix.rows[i];
      const alias = displayAlias(matrix.row_labels, "reference", i);
      rowAliases.push(alias);
      legend.push({
        alias,
        label: legendName(matrix.row_labels, rowFilenames, i, label),
        role: "reference",
        evidence_id: row?.evidence_id,
      });
    });
    matrix.col_labels.forEach((label, i) => {
      const alias = displayAlias(matrix.col_labels, "questioned", i);
      colAliases.push(alias);
      const cell = matrix.rows[0]?.cells[i];
      legend.push({
        alias,
        label: legendName(matrix.col_labels, colFilenames, i, label),
        role: "questioned",
        evidence_id: cell?.questioned_evidence_id,
      });
    });
  } else {
    matrix.row_labels.forEach((label, i) => {
      const alias = displayAlias(matrix.row_labels, "questioned", i);
      rowAliases.push(alias);
      const row = matrix.rows[i];
      if (!legend.some((e) => e.alias === alias)) {
        legend.push({
          alias,
          label: legendName(matrix.row_labels, rowFilenames, i, label),
          role: "questioned",
          evidence_id: row?.evidence_id,
        });
      }
    });
    matrix.col_labels.forEach((_label, i) => {
      colAliases.push(displayAlias(matrix.col_labels, "questioned", i));
    });
  }

  return { rowAliases, colAliases, legend };
}

/** Aliases por linha da grade posicional, alinhados ao rótulo de exame quando existir. */
export function buildCompareGridRowAliases(data: JpegComparePayload): string[] {
  const labels = data.comparisons.map((row) => row.label || row.filename || "");
  if (usesExamAxisLabels(labels)) {
    return labels.map((label) => label.trim());
  }

  const hasRefSection = data.comparisons.some((r) => r.row_section === "reference");
  const aliases: string[] = [];
  let refIdx = 0;
  let questIdx = 0;

  for (const row of data.comparisons) {
    if (hasRefSection && row.row_section === "reference") {
      aliases.push(aliasFor("reference", refIdx++));
    } else if (hasRefSection && row.row_section === "questioned") {
      aliases.push(aliasFor("questioned", questIdx++));
    } else {
      aliases.push(aliasFor("questioned", questIdx++));
    }
  }

  return aliases;
}
