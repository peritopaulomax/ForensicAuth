/**
 * Painel hexadecimal forense, somente leitura. A tela inteira fica em components/hex.
 */
import { useCallback, useMemo } from "react";
import { useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import "@/components/hex/hex.css";
import HexWorkbench from "@/components/hex/HexWorkbench";
import HexFileChooser from "@/components/hex/HexFileChooser";
import { BackLink, type HexBack } from "@/components/hex/HexHeader";
import { useCaseHexFiles } from "@/components/hex/hexFiles";
import { leaveHex, readHexOrigin } from "@/components/hex/hexNav";

export default function HexInspectorAnalysis() {
  const { caseId } = useParams<{ caseId: string }>();
  const [params, setParams] = useSearchParams();
  const location = useLocation();
  const navigate = useNavigate();
  const files = useCaseHexFiles(caseId);
  const activeId = params.get("evidence");
  const offset = byteParam(params.get("offset"));
  const length = byteParam(params.get("length"));
  const initial = useMemo(
    () => (offset == null ? null : { offset, length: length && length > 0 ? length : 1 }),
    [offset, length],
  );
  const from = readHexOrigin(location.state);

  const choose = useCallback(
    (id: string) => {
      const next = new URLSearchParams(params);
      next.set("evidence", id);
      next.delete("offset");
      next.delete("length");
      next.delete("tipo");
      setParams(next, { replace: true, state: location.state });
    },
    [params, setParams, location.state],
  );

  const back: HexBack | null = caseId
    ? {
        label: from?.label ?? "Caso",
        href: from?.url ?? `/cases/${caseId}`,
        onClick: () => leaveHex(navigate, caseId, from, (window.history.state as { idx?: number } | null)?.idx ?? 0),
      }
    : null;

  if (!caseId || !back) return null;

  if (!activeId) {
    return (
      <div className="hexwb">
        <header>
          <BackLink back={back} />
          <h1>Painel hexadecimal</h1>
          <span className="ro">Somente leitura</span>
        </header>
        <div className="hx-center">
          <p>Escolha o arquivo que quer examinar.</p>
          <HexFileChooser
            files={files.files}
            loading={files.loading}
            error={files.error}
            currentId={null}
            preferType={params.get("tipo")}
            onPick={(file) => choose(file.id)}
          />
        </div>
      </div>
    );
  }

  return <HexWorkbench evidenceId={activeId} files={files} back={back} onEvidence={choose} initial={initial} />;
}

function byteParam(raw: string | null): number | null {
  if (raw == null || !/^\d+$/.test(raw.trim())) return null;
  const value = Number(raw);
  return Number.isSafeInteger(value) ? value : null;
}
