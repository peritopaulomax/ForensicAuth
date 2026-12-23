/** Abre o painel hexadecimal no offset citado pela técnica. */
export default function HexJumpLink({
  caseId,
  evidenceId,
  offset = 0,
  length,
}: {
  caseId: string;
  evidenceId: string;
  offset?: number;
  length?: number;
}) {
  const params = new URLSearchParams({
    evidence: evidenceId,
    offset: String(Math.max(0, offset)),
  });
  if (length != null) params.set("length", String(length));
  return (
    <a href={`/cases/${caseId}/analysis/hex_inspector?${params.toString()}`}>
      Ver no hexadecimal
    </a>
  );
}
