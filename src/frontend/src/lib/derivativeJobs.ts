import { resolveTechniqueLabel } from "@/config/forensicTechniqueMeta";
import type { Evidence } from "@/types/api";

export type DerivativeGroupMode = "job" | "type";

export interface DerivativeJobGroup {
  id: string;
  techniqueId: string;
  techniqueLabel: string;
  procedure: string;
  parentIds: string[];
  parentNames: string[];
  completedAt: string | null;
  headline: string[];
  items: Evidence[];
}

export interface DerivativeFilters {
  query: string;
  techniqueId: string;
  parentId: string;
  fileType: string;
}

const ROLE_LABELS: Record<string, string> = {
  result: "Resultado",
  heatmap: "Mapa",
  overlay: "Sobreposição",
  mask: "Máscara",
  report: "Relatório",
  scores: "Escores",
  prnu_fingerprint: "Impressão digital PRNU",
};

const HEADLINE_KEYS: Array<[string, string]> = [
  ["pce", "PCE"],
  ["lr", "LR"],
  ["log10_lr", "log10 LR"],
  ["score", "Escore"],
  ["ensemble_score", "Escore"],
  ["inference_device", "Dispositivo"],
  ["mode", "Modo"],
];

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function asString(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

export function derivativeJobId(evidence: Evidence): string {
  const meta = evidence.extra_metadata || {};
  return String(meta.derivation_group_id || meta.source_job_id || evidence.id);
}

export function derivativeTechniqueId(evidence: Evidence): string {
  return asString((evidence.extra_metadata || {}).technique);
}

export function derivativeProcedure(evidence: Evidence): string {
  const meta = evidence.extra_metadata || {};
  const summary = asString(meta.procedure_summary);
  if (summary) return summary;
  const technique = derivativeTechniqueId(evidence);
  return technique ? resolveTechniqueLabel(technique) : "Procedimento não informado";
}

export function derivativeParentIds(evidence: Evidence): string[] {
  const meta = evidence.extra_metadata || {};
  const listed = Array.isArray(meta.parent_evidence_ids)
    ? meta.parent_evidence_ids.filter((id): id is string => typeof id === "string" && id.length > 0)
    : [];
  if (listed.length > 0) return listed;
  const single = asString(meta.parent_evidence_id);
  return single ? [single] : [];
}

export function parentDisplayName(
  parentId: string,
  lookup: Map<string, Evidence>,
  evidence?: Evidence,
): string {
  const known = lookup.get(parentId);
  if (known?.original_filename) return known.original_filename;
  const inputs = Array.isArray(evidence?.extra_metadata?.parent_inputs)
    ? evidence?.extra_metadata?.parent_inputs
    : [];
  for (const input of inputs) {
    const row = asRecord(input);
    if (asString(row.evidence_id) === parentId && asString(row.original_filename)) {
      return asString(row.original_filename);
    }
  }
  return "insumo excluído";
}

export function artifactRoleLabel(role: unknown): string {
  const raw = asString(role);
  if (!raw) return "Artefato";
  if (ROLE_LABELS[raw]) return ROLE_LABELS[raw];
  if (raw.startsWith("similarity_matrix_")) return "Matriz de similaridade";
  return raw.replace(/_/g, " ");
}

export function artifactDisplayTitle(evidence: Evidence): string {
  const meta = evidence.extra_metadata || {};
  const label = asString(meta.label);
  if (label) return label;
  const role = artifactRoleLabel(meta.artifact_role);
  const artifact = asString(meta.artifact_filename);
  if (artifact) return `${role} · ${artifact}`;
  return role;
}

function headlineFromOutputs(outputs: Record<string, unknown>): string[] {
  const parts: string[] = [];
  for (const [key, label] of HEADLINE_KEYS) {
    const value = outputs[key];
    if (typeof value === "number" && Number.isFinite(value)) {
      parts.push(`${label} ${value}`);
    } else if (typeof value === "string" && value.trim()) {
      parts.push(`${label} ${value.trim()}`);
    }
  }
  return parts;
}

function jobCompletedAt(evidence: Evidence): string | null {
  const meta = evidence.extra_metadata || {};
  const provenance = asRecord(meta.provenance);
  const operation = asRecord(provenance.operation);
  const fromJob = asString(operation.job_completed_at);
  if (fromJob) return fromJob;
  return evidence.created_at || null;
}

function newestTimestamp(group: DerivativeJobGroup): number {
  const stamps = [
    group.completedAt,
    ...group.items.map((item) => item.created_at),
  ]
    .filter((value): value is string => Boolean(value))
    .map((value) => Date.parse(value))
    .filter((value) => Number.isFinite(value));
  return stamps.length > 0 ? Math.max(...stamps) : 0;
}

/** No painel hexadecimal o job é a leitura do arquivo; o que cada derivado mostra é recorte dela. */
function groupProcedure(techniqueId: string, items: Evidence[]): string {
  if (techniqueId !== "hex_inspector" || new Set(items.map(derivativeProcedure)).size < 2) return derivativeProcedure(items[0]);
  const parameters = asRecord((items[0].extra_metadata || {}).parameters);
  const version = asString(parameters.reader_version);
  return `Leitura hexadecimal${version ? ` · leitor ${version}` : ""}`;
}

export function groupDerivativesByJob(
  derivatives: Evidence[],
  lookup: Map<string, Evidence>,
): DerivativeJobGroup[] {
  const buckets = new Map<string, Evidence[]>();
  for (const evidence of derivatives) {
    const key = derivativeJobId(evidence);
    const bucket = buckets.get(key) ?? [];
    bucket.push(evidence);
    buckets.set(key, bucket);
  }

  const groups: DerivativeJobGroup[] = [];
  for (const [id, items] of buckets) {
    const ordered = [...items].sort((a, b) =>
      artifactDisplayTitle(a).localeCompare(artifactDisplayTitle(b), "pt-BR"),
    );
    const first = ordered[0];
    const techniqueId = derivativeTechniqueId(first);
    const parentIds: string[] = [];
    for (const item of ordered) {
      for (const parentId of derivativeParentIds(item)) {
        if (!parentIds.includes(parentId)) parentIds.push(parentId);
      }
    }
    const outputs = ordered
      .map((item) => asRecord((item.extra_metadata || {}).derivation_outputs))
      .find((row) => Object.keys(row).length > 0) ?? {};
    const completedTimes = ordered
      .map(jobCompletedAt)
      .filter((value): value is string => Boolean(value))
      .sort();
    const completed = completedTimes.length > 0 ? completedTimes[completedTimes.length - 1] : null;

    groups.push({
      id,
      techniqueId,
      techniqueLabel: techniqueId ? resolveTechniqueLabel(techniqueId) : "Técnica não informada",
      procedure: groupProcedure(techniqueId, ordered),
      parentIds,
      parentNames: parentIds.map((parentId) => parentDisplayName(parentId, lookup, first)),
      completedAt: completed,
      headline: headlineFromOutputs(outputs),
      items: ordered,
    });
  }

  return groups.sort((a, b) => newestTimestamp(b) - newestTimestamp(a));
}

export function filterDerivatives(
  derivatives: Evidence[],
  filters: DerivativeFilters,
  lookup: Map<string, Evidence>,
): Evidence[] {
  const query = filters.query.trim().toLowerCase();
  return derivatives.filter((evidence) => {
    if (filters.techniqueId && derivativeTechniqueId(evidence) !== filters.techniqueId) return false;
    if (filters.fileType && evidence.file_type !== filters.fileType) return false;
    if (filters.parentId && !derivativeParentIds(evidence).includes(filters.parentId)) return false;
    if (!query) return true;
    const haystack = [
      evidence.original_filename,
      artifactDisplayTitle(evidence),
      derivativeProcedure(evidence),
      resolveTechniqueLabel(derivativeTechniqueId(evidence)),
      ...derivativeParentIds(evidence).map((id) => parentDisplayName(id, lookup, evidence)),
    ]
      .join(" ")
      .toLowerCase();
    return haystack.includes(query);
  });
}

export function formatJobTimestamp(value: string | null): string {
  if (!value) return "Data não informada";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("pt-BR");
}
