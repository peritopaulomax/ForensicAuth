import { useEffect, useRef, useState } from "react";
import type { HexTemplate } from "../hexApi";
import KsyEditor from "../KsyEditor";
import guide from "../ksy/guia.ksy?raw";
import { downloadKsy, errorLine } from "../templateModel";
import { STATUS_TEXT, type Draft, type TemplatesState } from "../useHexTemplates";

const STEPS = ["Rascunho: só você usa", "Enviado ao administrador", "Aprovado: todos usam"];
const STEP_OF: Record<HexTemplate["status"], number> = { draft: 0, returned: 0, submitted: 1, approved: 2 };

export default function TemplateTab({ t, selStart }: { t: TemplatesState; selStart: number }) {
  const [reason, setReason] = useState("");
  const [returning, setReturning] = useState(false);
  const [removing, setRemoving] = useState(false);
  const picker = useRef<HTMLInputElement>(null);
  const row = t.editing;

  useEffect(() => {
    if (!t.editingId && t.activeId) t.setEditingId(t.activeId);
  }, [t, t.editingId, t.activeId]);
  useEffect(() => {
    setReturning(false);
    setRemoving(false);
    setReason("");
  }, [row?.id]);

  const mineList = t.templates.filter(t.mine);
  const others = t.templates.filter((x) => !t.mine(x));
  const group = (title: string, list: HexTemplate[]) =>
    list.length ? (
      <>
        <b>{title}</b>
        <div style={{ marginTop: 5 }}>
          {list.map((x) => (
            <button type="button" key={x.id} className={x.id === row?.id ? "on" : ""} onClick={() => t.setEditingId(x.id)}>
              {x.name}
              {x.version > 1 ? ` (versão ${x.version})` : ""}
              <span>
                {STATUS_TEXT[x.status]}
                {t.activeId === x.id ? " · em uso" : ""}
                {t.drafts[x.id] ? " · não salvo" : ""}
                {!t.mine(x) && x.author ? ` · ${x.author}` : ""}
              </span>
            </button>
          ))}
        </div>
      </>
    ) : null;

  const saved: Draft = { name: row?.name ?? "", source: row?.source ?? "" };
  const draft = (row && t.drafts[row.id]) || saved;
  const dirty = draft.name !== saved.name || draft.source !== saved.source;
  const change = (part: Partial<Draft>) => {
    if (!row) return;
    const next = { ...draft, ...part };
    t.setDraft(row.id, next.name === saved.name && next.source === saved.source ? null : next);
  };
  const inUse = !!row && t.activeId === row.id;
  const editable = !!row && (t.mine(row) || row.status === "approved");
  const canSubmit = !!row && t.mine(row) && (row.status === "draft" || row.status === "returned");
  const canRemove = !!row && (row.status === "approved" ? t.isAdmin : t.mine(row));
  const canReview = !!row && t.isAdmin && row.status === "submitted";

  const save = () => {
    if (!row || t.busy) return;
    if (dirty && editable) void t.save(row, draft);
    else void t.apply(row.id);
  };
  const refused = row && t.saveError?.id === row.id ? t.saveError.message : "";
  // Erro da leitura vale para o texto salvo: se já mudou, a linha pode ser outra.
  const problem = refused || (inUse && !dirty ? t.applyError || t.stopReason : "");
  return (
    <div className="tpl">
      <div className="tl">
        <button type="button" className="b pri" style={{ height: 34 }} title="Abre um exemplo comentado que já funciona, a partir da posição selecionada" onClick={() => void t.create(selStart)}>
          Novo template
        </button>
        <button type="button" className="b" style={{ height: 34 }} onClick={() => picker.current?.click()}>
          Importar .ksy
        </button>
        <input
          ref={picker}
          type="file"
          accept=".ksy,.yaml,.yml"
          hidden
          aria-label="Arquivo .ksy"
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = "";
            if (file) void t.importFile(file);
          }}
        />
        {group("Meus", mineList)}
        {group("Da instituição", others)}
        {t.models.length ? (
          <>
            <b>Modelos prontos</b>
            <p className="mut" style={{ margin: "2px 0 5px", fontSize: 13 }}>
              Versões simples da leitura automática, para copiar e adaptar.
            </p>
            {t.models.map((m) => (
              <div key={m.id} className="md">
                <span title={m.title}>{m.title}</span>
                <button type="button" className="b" title={`Criar um template a partir de ${m.title}`} onClick={() => void t.createFrom(m.title, m.source)}>
                  Usar
                </button>
                <button type="button" className="b" title={`Baixar ${m.id}.ksy`} onClick={() => downloadKsy(m.id, m.source)}>
                  Baixar
                </button>
              </div>
            ))}
          </>
        ) : null}
        {t.listError ? <p className="mut">{t.listError}</p> : null}
      </div>
      <div>
        {t.importError ? (
          <p className="hx-banner err" role="alert" style={{ margin: "0 0 8px" }}>
            Não importado. {t.importError}
          </p>
        ) : null}
        {!row ? (
          <>
            <p style={{ margin: "9px 0 0" }}>
              Um template ensina o painel a ler um formato que ele não conhece. É um texto na linguagem <b>.ksy</b> (Kaitai Struct), com a
              ordem, o tamanho e o tipo de cada parte do arquivo.
            </p>
            <p style={{ margin: "9px 0 0" }}>
              <b>Novo template</b> abre um exemplo comentado que já funciona. Também dá para importar um .ksy ou partir de um modelo
              pronto. Para só destacar um trecho, use <b>Marcar trecho</b>.
            </p>
          </>
        ) : (
          <>
            <div className="hd">
              <div className="rw">
                <input
                  value={draft.name}
                  aria-label="Nome do template"
                  maxLength={120}
                  readOnly={!editable}
                  style={{ fontWeight: 600, flex: "1 1 170px" }}
                  onChange={(e) => change({ name: e.target.value })}
                  onKeyDown={(e) => e.key === "Enter" && save()}
                />
                {editable ? (
                  <button type="button" className="b pri" title="Ctrl+Enter" disabled={t.busy || !dirty} onClick={save}>
                    {t.busy ? "Salvando…" : "Salvar e aplicar"}
                  </button>
                ) : null}
                {dirty ? (
                  <button type="button" className="b" onClick={() => t.setDraft(row.id, null)}>
                    Desfazer alterações
                  </button>
                ) : (
                  <button type="button" className={`b ${inUse ? "on" : ""}`} onClick={() => void t.apply(inUse ? null : row.id)}>
                    {inUse ? "Em uso: parar de usar" : "Usar neste arquivo"}
                  </button>
                )}
                <button type="button" className="b" onClick={() => downloadKsy(draft.name || row.name, draft.source)}>
                  Baixar .ksy
                </button>
                {canRemove ? (
                  <button type="button" className="b" aria-expanded={removing} onClick={() => setRemoving((v) => !v)}>
                    {row.status === "approved" ? "Retirar de uso" : "Excluir"}
                  </button>
                ) : null}
              </div>
              {removing && canRemove ? (
                <div className="hx-banner err rw" role="alert" style={{ margin: "0 0 8px" }}>
                  <span style={{ flex: "1 1 300px" }}>
                    {row.status === "approved"
                      ? `Retirar “${row.name}” de uso? Ninguém mais poderá aplicá-lo.`
                      : `Excluir “${row.name}”? Não dá para desfazer.`}{" "}
                    Os derivados já salvos com ele não mudam.
                  </span>
                  <button type="button" className="b" onClick={() => void t.remove(row)}>
                    {row.status === "approved" ? "Sim, retirar" : "Sim, excluir"}
                  </button>
                  <button type="button" className="b" autoFocus onClick={() => setRemoving(false)}>
                    Cancelar
                  </button>
                </div>
              ) : null}
              {refused ? (
                <p className="hx-banner err" role="alert" style={{ margin: "0 0 8px" }}>
                  Não foi salvo. {refused}
                </p>
              ) : problem ? (
                <p className={`hx-banner ${t.applyError ? "err" : "warn"}`} role="status" style={{ margin: "0 0 8px" }}>
                  {t.applyError ? "" : "Leitura incompleta: "}
                  {problem}
                </p>
              ) : null}
            </div>
            {row.status === "returned" && row.review_note ? (
              <p className="hx-banner warn" style={{ margin: "0 0 8px" }}>
                Devolvido pelo administrador: {row.review_note}
              </p>
            ) : null}
            {!editable ? <p className="mut">Template de outro autor, ainda não aprovado: só leitura.</p> : null}
            {editable && row.status === "approved" ? <p className="mut">Já aprovado: salvar cria uma versão nova, em rascunho.</p> : null}
            <KsyEditor
              key={row.id}
              value={draft.source}
              onChange={(source) => change({ source })}
              errorLine={problem ? errorLine(problem) : null}
              readOnly={!editable}
              onSave={save}
            />
            <div className="rw" style={{ marginTop: 10 }}>
              <div className="stp">
                {STEPS.map((label, i) => (
                  <span key={label} className={i === STEP_OF[row.status] ? "on" : ""}>
                    {label}
                  </span>
                ))}
              </div>
              {canSubmit ? (
                <button
                  type="button"
                  className="b"
                  onClick={() => void t.transition("submit")}
                  disabled={dirty}
                  title={dirty ? "Salve antes de enviar" : undefined}
                >
                  Enviar para aprovação
                </button>
              ) : null}
              {canReview ? (
                <>
                  <button type="button" className="b" onClick={() => void t.transition("approve")}>
                    Aprovar
                  </button>
                  <button type="button" className="b" onClick={() => setReturning((v) => !v)}>
                    Devolver
                  </button>
                </>
              ) : null}
            </div>
            {returning ? (
              <form
                className="rw"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (!reason.trim()) return;
                  void t.transition("return", reason.trim()).then(() => setReturning(false));
                }}
              >
                <input
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  placeholder="Motivo da devolução (obrigatório)"
                  aria-label="Motivo da devolução"
                  style={{ flex: "1 1 260px" }}
                  autoFocus
                />
                <button type="submit" className="b" disabled={!reason.trim()}>
                  Devolver ao autor
                </button>
              </form>
            ) : null}
          </>
        )}
        <details className="gd">
          <summary>Guia rápido: um .ksy com as regras mais usadas</summary>
          <pre>{guide}</pre>
        </details>
      </div>
    </div>
  );
}
