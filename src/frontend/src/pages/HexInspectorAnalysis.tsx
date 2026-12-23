/**
 * Painel hexadecimal forense, somente leitura. A tela inteira fica em components/hex.
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import HexWorkbench from "@/components/hex/HexWorkbench";
import { useGroupAwareEvidence } from "@/hooks/useGroupAwareEvidence";
import { listCaseEvidences } from "@/services/evidence";

export default function HexInspectorAnalysis() {
  const { caseId } = useParams<{ caseId: string }>();
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const applyEvidence = useCallback(() => undefined, []);
  const { evidenceId } = useGroupAwareEvidence(caseId || "", applyEvidence);
  const [picked, setPicked] = useState<string | null>(params.get("evidence"));
  const [evidences, setEvidences] = useState<{ id: string; name: string }[]>([]);
  const [listError, setListError] = useState("");
  const activeId = picked || evidenceId;
  const offset = byteParam(params.get("offset"));
  const length = byteParam(params.get("length"));
  const initial = useMemo(
    () => (offset == null ? null : { offset, length: length && length > 0 ? length : 1 }),
    [offset, length],
  );

  useEffect(() => {
    if (!caseId) return;
    listCaseEvidences(caseId)
      .then((items) => setEvidences(items.map((item) => ({ id: item.id, name: item.original_filename }))))
      .catch(() => setListError("Não foi possível listar as evidências do caso."));
  }, [caseId]);

  const choose = useCallback(
    (id: string) => {
      setPicked(id);
      const next = new URLSearchParams(params);
      next.set("evidence", id);
      next.delete("offset");
      next.delete("length");
      setParams(next, { replace: true });
    },
    [params, setParams],
  );

  if (!caseId) return null;
  const backHref = `/cases/${caseId}`;

  if (!activeId) {
    return (
      <div className="hexwb">
        <header>
          <a
            className="hx-back"
            href={backHref}
            onClick={(e) => {
              e.preventDefault();
              navigate(backHref);
            }}
          >
            ← Caso
          </a>
          <h1>Painel hexadecimal</h1>
          <span className="ro">Somente leitura</span>
        </header>
        <div className="hx-center">
          <p>Escolha a evidência que quer examinar.</p>
          {listError ? <p className="hx-banner err">{listError}</p> : null}
          <div className="rw">
            {evidences.map((item) => (
              <button type="button" className="b" key={item.id} onClick={() => choose(item.id)}>
                {item.name}
              </button>
            ))}
          </div>
        </div>
      </div>
    );
  }

  return (
    <HexWorkbench
      evidenceId={activeId}
      evidences={evidences}
      backHref={backHref}
      onEvidence={choose}
      initial={initial}
    />
  );
}

function byteParam(raw: string | null): number | null {
  if (raw == null || !/^\d+$/.test(raw.trim())) return null;
  const value = Number(raw);
  return Number.isSafeInteger(value) ? value : null;
}
