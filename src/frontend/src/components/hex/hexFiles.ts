/** Arquivos do caso para o seletor do painel: evidências e derivados, agrupados por tipo. */
import { useEffect, useState } from "react";
import { derivativeParentIds } from "@/lib/derivativeJobs";
import { EVIDENCE_TYPE_LABELS, EVIDENCE_TYPE_ORDER } from "@/lib/evidenceByType";
import { evidenceItemLabel } from "@/lib/evidenceLabel";
import { questionedGroupLabel, DEFAULT_QUESTIONED_LABEL } from "@/lib/questionedGroupLabel";
import { listCaseDerivatives, listCaseEvidences } from "@/services/evidence";
import type { Evidence } from "@/types/api";

export interface HexFile {
  id: string;
  name: string;
  type: string;
  size: number;
  sha256: string;
  /** Rótulo de exame (Q1, R1…), vazio quando não definido. */
  label: string;
  /** Rótulo do grupo de questionados; vazio quando é o padrão. */
  group: string;
  derived: boolean;
  /** Arquivo de origem do derivado, quando conhecido. */
  parent: string;
}

export interface HexFileGroup {
  type: string;
  title: string;
  files: HexFile[];
}

const TYPE_ORDER: string[] = [...EVIDENCE_TYPE_ORDER, "documento"];

export function toHexFiles(originals: Evidence[], derivatives: Evidence[]): HexFile[] {
  const byId = new Map(originals.map((ev) => [ev.id, ev]));
  const row = (ev: Evidence, derived: boolean): HexFile => {
    const group = questionedGroupLabel(ev);
    const parentId = derived ? derivativeParentIds(ev)[0] : undefined;
    return {
      id: ev.id,
      name: ev.original_filename,
      type: ev.file_type || "outros",
      size: ev.file_size,
      sha256: ev.sha256,
      label: evidenceItemLabel(ev),
      group: group === DEFAULT_QUESTIONED_LABEL ? "" : group,
      derived,
      parent: parentId ? byId.get(parentId)?.original_filename ?? "" : "",
    };
  };
  const seen = new Set<string>();
  const out: HexFile[] = [];
  for (const ev of originals) {
    if (seen.has(ev.id)) continue;
    seen.add(ev.id);
    out.push(row(ev, false));
  }
  for (const ev of derivatives) {
    if (seen.has(ev.id)) continue;
    seen.add(ev.id);
    out.push(row(ev, true));
  }
  return out;
}

function fold(text: string): string {
  return text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
}

export function matchesFile(file: HexFile, query: string): boolean {
  const words = fold(query).split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const hay = fold(
    [file.name, file.label, file.group, file.parent, file.derived ? "derivado" : "", file.sha256.slice(0, 16), EVIDENCE_TYPE_LABELS[file.type] ?? file.type].join(" "),
  );
  return words.every((w) => hay.includes(w));
}

/** Grupos na ordem dos tipos do caso; dentro de cada um, evidências antes dos derivados e rótulo antes do nome. */
export function groupHexFiles(files: HexFile[], query = ""): HexFileGroup[] {
  const groups = new Map<string, HexFile[]>();
  for (const file of files) {
    if (!matchesFile(file, query)) continue;
    const list = groups.get(file.type) ?? [];
    list.push(file);
    groups.set(file.type, list);
  }
  const rank = (type: string) => {
    const i = TYPE_ORDER.indexOf(type);
    return i < 0 ? TYPE_ORDER.length : i;
  };
  return [...groups.entries()]
    .sort(([a], [b]) => rank(a) - rank(b) || a.localeCompare(b))
    .map(([type, list]) => ({
      type,
      title: EVIDENCE_TYPE_LABELS[type] ?? type,
      files: [...list].sort(
        (a, b) =>
          Number(a.derived) - Number(b.derived) ||
          (a.label || "\uffff").localeCompare(b.label || "\uffff", "pt-BR", { numeric: true }) ||
          a.name.localeCompare(b.name, "pt-BR", { numeric: true }),
      ),
    }));
}

/** Evidências e derivados do caso. Falha numa das listas não esconde a outra. */
export function useCaseHexFiles(caseId: string | undefined) {
  const [files, setFiles] = useState<HexFile[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    if (!caseId) return;
    let alive = true;
    setLoading(true);
    Promise.allSettled([listCaseEvidences(caseId), listCaseDerivatives(caseId)]).then(([originals, derived]) => {
      if (!alive) return;
      setFiles(
        toHexFiles(
          originals.status === "fulfilled" ? originals.value : [],
          derived.status === "fulfilled" ? derived.value : [],
        ),
      );
      const failed = [originals.status === "rejected" ? "evidências" : "", derived.status === "rejected" ? "derivados" : ""].filter(Boolean);
      setError(failed.length ? `Não foi possível listar ${failed.join(" e ")} do caso.` : "");
      setLoading(false);
    });
    return () => {
      alive = false;
    };
  }, [caseId]);
  return { files, error, loading };
}
