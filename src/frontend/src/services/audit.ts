/** Chain-of-custody audit API. */

import api from "./api";

export interface CustodyRecord {
  id: string;
  record_type: string;
  case_id: string;
  evidence_id: string | null;
  job_id: string | null;
  user_id: string;
  sha256_input: string | null;
  sha256_output: string | null;
  sha256_params: string | null;
  details: Record<string, unknown>;
  previous_record_hash: string | null;
  record_hash: string;
  timestamp: string;
}

export interface AcknowledgedDivergence {
  record_id: string;
  chain_sequence: number;
  user_id: string;
  actor_username?: string | null;
  justification?: string | null;
  timestamp?: string | null;
}

export interface VerifyChainResult {
  valid: boolean;
  records_checked: number;
  first_invalid: string | null;
  reason?: string | null;
  compromised?: boolean | null;
  acknowledged_divergences?: AcknowledgedDivergence[] | null;
}

export async function listAuditRecords(params: {
  case_id: string;
  evidence_id?: string;
  job_id?: string;
}): Promise<CustodyRecord[]> {
  const { data } = await api.get<CustodyRecord[]>("/audit", { params });
  return data;
}

export async function verifyCaseChain(caseId: string): Promise<VerifyChainResult> {
  const { data } = await api.get<VerifyChainResult>(`/audit/verify-case/${caseId}`);
  return data;
}

export interface VerifyRecordResult {
  valid: boolean;
  record: CustodyRecord;
  computed_hash: string;
  signature_valid: boolean | null;
  signature_status?: SignatureStatus | null;
  signature_status_label?: string | null;
  signature_fingerprint?: string | null;
}

export async function verifyRecord(recordId: string): Promise<VerifyRecordResult> {
  const { data } = await api.get<VerifyRecordResult>(`/audit/verify/${recordId}`);
  return data;
}

export type SignatureStatus = "local" | "origin" | "origin_key_missing" | "invalid" | "unsigned";

export type ForensicStatus =
  | "verified"
  | "origin_unconfirmed"
  | "divergence_acknowledged"
  | "origin_key_missing"
  | "compromised";

export interface SignedRecordRef {
  record_id: string;
  chain_sequence: number;
  fingerprint?: string | null;
}

export interface CustodyKeyInfo {
  fingerprint: string;
  fingerprint_display?: string;
  label?: string | null;
  source_record_type?: string | null;
  source_record_id?: string | null;
  package_sha256?: string | null;
}

export interface ForensicIntegrityReport {
  valid: boolean;
  status?: ForensicStatus;
  chain: VerifyChainResult;
  signatures: {
    checked: number;
    invalid: SignedRecordRef[];
    valid_local?: number;
    valid_origin?: SignedRecordRef[];
    origin_key_missing?: SignedRecordRef[];
    status_label?: string;
    local_key?: CustodyKeyInfo | null;
    origin_keys?: CustodyKeyInfo[];
  };
  files: {
    checked: number;
    missing: { evidence_id: string; path: string }[];
    hash_mismatch: { evidence_id: string; expected: string; actual: string | null }[];
  };
  provenance: { issues: { evidence_id: string; issue: string }[] };
  closures: {
    closure_sequence: number;
    manifest_valid: boolean;
    signatures_valid: boolean;
  }[];
  warnings: string[];
  generated_at: string;
  timeline?: { id: string; record_type: string; timestamp: string; chain_sequence: number }[];
}

export async function verifyCaseForensic(caseId: string): Promise<ForensicIntegrityReport> {
  const { data } = await api.get<ForensicIntegrityReport>(
    `/audit/verify-case-forensic/${caseId}`
  );
  return data;
}

export type StatusTone = "ok" | "attention" | "warning" | "danger";

/** Situação do caso para faixa e painel: `valid` sozinho não distingue chave de origem ausente. */
export function forensicStatusView(report: ForensicIntegrityReport): {
  status: ForensicStatus;
  tone: StatusTone;
  title: string;
  detail: string;
} {
  const status: ForensicStatus = report.status ?? (report.valid ? "verified" : "compromised");
  const missing = report.signatures?.origin_key_missing?.length ?? 0;
  const origin = report.signatures?.valid_origin?.length ?? 0;
  switch (status) {
    case "verified":
      return { status, tone: "ok", title: "Integridade verificada", detail: "cadeia, assinaturas e arquivos conferidos" };
    case "origin_unconfirmed":
      return {
        status,
        tone: "attention",
        title: "Válida pela chave de origem, origem não confirmada",
        detail: `${origin} elo(s) importado(s) conferem pela chave da instância de origem; a autenticidade dessa chave não foi confirmada por esta instalação`,
      };
    case "divergence_acknowledged":
      return {
        status,
        tone: "attention",
        title: "Divergência de selo reconhecida pelo administrador",
        detail: "a decisão está registrada em elo próprio da cadeia",
      };
    case "origin_key_missing":
      return {
        status,
        tone: "warning",
        title: "Chave de origem ausente",
        detail: `a assinatura de ${missing} elo(s) importado(s) não pode ser conferida: esta instalação não tem a chave pública da instância de origem. Sem ela, não é possível confirmar nem descartar alteração nesses elos. O administrador pode recuperar a chave informando o VCP original`,
      };
    default:
      return {
        status: "compromised",
        tone: "danger",
        title: "Integridade comprometida",
        detail: forensicFailureSummary(report) ?? "falha na verificacao",
      };
  }
}

export const TONE_COLORS: Record<StatusTone, { bg: string; fg: string; border: string }> = {
  ok: { bg: "#ecfdf5", fg: "#065f46", border: "#a7f3d0" },
  attention: { bg: "#eff6ff", fg: "#1e3a8a", border: "#bfdbfe" },
  warning: { bg: "#fffbeb", fg: "#92400e", border: "#fde68a" },
  danger: { bg: "#fef2f2", fg: "#991b1b", border: "#fecaca" },
};

/** Resumo curto para banner/UI quando a verificação forense falha. */
export function forensicFailureSummary(report: ForensicIntegrityReport | null | undefined): string | null {
  if (!report || report.valid) return null;
  const parts: string[] = [];
  if (report.chain && !report.chain.valid) {
    parts.push(
      report.chain.reason?.startsWith("custody_seal_invalid")
        ? "selo do caso não fecha no último elo (elo removido ou alterado)"
        : "cadeia de custodia"
    );
  }
  const invalidSigs = report.signatures?.invalid?.length ?? 0;
  if (invalidSigs > 0) {
    parts.push(
      `${invalidSigs} assinatura(s) Ed25519 invalida(s) (chave do sistema ou registro alterado)`
    );
  }
  const missing = report.files?.missing?.length ?? 0;
  const mismatch = report.files?.hash_mismatch?.length ?? 0;
  if (missing > 0 || mismatch > 0) {
    parts.push("arquivos de evidencia");
  }
  if ((report.provenance?.issues?.length ?? 0) > 0) parts.push("proveniencia");
  const badClosures = (report.closures ?? []).filter(
    (c) => !c.signatures_valid || !c.manifest_valid
  );
  if (badClosures.length > 0) parts.push("fechamento(s) do caso");
  return parts.length > 0 ? parts.join("; ") : "falha nao especificada";
}

export async function downloadForensicReport(
  caseId: string,
  format: "json" | "html" = "json"
): Promise<Blob> {
  const { data } = await api.get(`/audit/verify-case-forensic/${caseId}/report`, {
    params: { format },
    responseType: "blob",
  });
  return data;
}

export async function downloadCustodyNarrativeReport(
  caseId: string,
  format: "html" | "md" = "html"
): Promise<Blob> {
  const { data } = await api.get(`/audit/case/${caseId}/narrative-report`, {
    params: { format },
    responseType: "blob",
  });
  return data;
}

export async function getCaseSigningKeys(caseId: string): Promise<{
  local_key: CustodyKeyInfo & { public_key_pem: string };
  origin_keys: (CustodyKeyInfo & { public_key_pem?: string })[];
}> {
  const { data } = await api.get(`/audit/case/${caseId}/signing-keys`);
  return data;
}

export async function recordSealDecision(
  caseId: string,
  justification: string
): Promise<{ record_id: string; chain: VerifyChainResult }> {
  const { data } = await api.post(`/audit/case/${caseId}/seal-decision`, {
    decision: "reconhecer_divergencia",
    justification,
  });
  return data;
}

export async function recoverOriginKeys(caseId: string, file: File): Promise<Record<string, unknown>> {
  const form = new FormData();
  form.append("file", file);
  const { data } = await api.post(`/cases/${caseId}/origin-keys`, form, {
    headers: { "Content-Type": "multipart/form-data" },
  });
  return data;
}

export interface SystemAlert {
  id: string;
  kind: string;
  severity: string;
  message: string;
  details: Record<string, unknown>;
  created_at: string | null;
  acknowledged_at: string | null;
  acknowledged_by: string | null;
  acknowledgement_note: string | null;
}

export async function listSystemAlerts(): Promise<{ alerts: SystemAlert[]; open: number }> {
  const { data } = await api.get(`/audit/system-alerts`);
  return data;
}

export async function acknowledgeSystemAlert(alertId: string, note: string): Promise<SystemAlert> {
  const { data } = await api.post(`/audit/system-alerts/${alertId}/acknowledge`, { note });
  return data;
}

export const RECORD_TYPE_LABELS: Record<string, string> = {
  evidence_upload: "Upload de evidencia",
  evidence_deleted: "Exclusao de evidencia",
  evidence_group_label_changed: "Rotulo de grupo alterado",
  case_deleted: "Exclusao de caso (arquivos removidos)",
  case_restored: "Restauracao de caso (arquivos devolvidos pelo VCP)",
  derivative_saved: "Derivado salvo",
  report_generated: "Laudo gerado",
  case_shared: "Caso compartilhado",
  case_unshared: "Compartilhamento revogado",
  case_closed: "Caso fechado",
  case_reopened: "Caso reaberto",
  case_closure_signed: "Assinatura de fechamento",
  custody_signing_repair: "Correcao de assinaturas Ed25519 (operador)",
  case_imported: "Caso importado de outra instancia",
  origin_keys_recovered: "Chaves de origem informadas pelo administrador",
  custody_seal_decision: "Decisao do administrador sobre selo divergente",
  case_imported_peritus: "Caso importado do Peritus Desktop",
  peritus_file_imported: "Arquivo Peritus Desktop importado",
  case_exported_peritus: "Caso Peritus exportado",
  analysis_started: "Analise iniciada (registro historico)",
  analysis_completed: "Analise concluida (registro historico)",
  analysis_failed: "Analise falhou (registro historico)",
};
