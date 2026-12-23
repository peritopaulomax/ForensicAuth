import { useEffect, useRef, useState } from "react";
import type { HexTemplate } from "../hexApi";
import type { ByteCache } from "../hexData";
import { hx } from "../hexFormat";
import {
  FIELD_COLORS,
  MAX_REPEAT,
  TYPE_NAME,
  TYPE_SIZE,
  downloadKsy,
  fieldSize,
  readValue,
  recordSize,
  toKsy,
  type FieldType,
  type TplTable,
} from "../templateModel";
import { STATUS_TEXT, type TemplatesState } from "../useHexTemplates";

const STEPS = ["Rascunho: só você usa", "Enviado ao administrador", "Aprovado: todos usam"];
const STEP_OF: Record<HexTemplate["status"], number> = { draft: 0, returned: 0, submitted: 1, approved: 2 };

interface Props {
  t: TemplatesState;
  bytes: ByteCache;
  version: number;
  size: number;
  selStart: number;
}

export default function TemplateTab({ t, bytes, version, size, selStart }: Props) {
  const [asText, setAsText] = useState(false);
  const [text, setText] = useState("");
  const [name, setName] = useState("");
  const [reason, setReason] = useState("");
  const [returning, setReturning] = useState(false);
  const picker = useRef<HTMLInputElement>(null);
  const row = t.editing ?? (t.templates.find((x) => x.id === t.activeId) || null);
  const table = row ? t.table && t.editing?.id === row.id ? t.table : null : null;
  const textOnly = !!row && !table;

  useEffect(() => {
    if (!t.editingId && t.activeId) t.setEditingId(t.activeId);
  }, [t, t.editingId, t.activeId]);
  useEffect(() => {
    setName(row?.name ?? "");
    setText(row?.source ?? "");
    setReturning(false);
    setReason("");
  }, [row?.id, row?.source, row?.name]);

  const recordEnd = table ? table.start + recordSize(table) : 0;
  useEffect(() => {
    if (table && table.fields.length) void bytes.ensure(table.start, Math.min(size, recordEnd)).catch(() => undefined);
  }, [bytes, table, recordEnd, size]);
  void version;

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
                {!t.mine(x) && x.author ? ` · ${x.author}` : ""}
              </span>
            </button>
          ))}
        </div>
      </>
    ) : null;

  const update = (fn: (draft: TplTable) => void) => {
    if (!row || !table) return;
    const draft: TplTable = { ...table, fields: table.fields.map((f) => ({ ...f })) };
    fn(draft);
    void t.save(row, name || row.name, toKsy(name || row.name, draft));
  };

  const inUse = !!row && t.activeId === row.id;
  const editable = !!row && (t.mine(row) || row.status === "approved");
  const canSubmit = !!row && t.mine(row) && (row.status === "draft" || row.status === "returned");
  const canReview = !!row && t.isAdmin && row.status === "submitted";

  let offset = table?.start ?? 0;
  return (
    <div className="tpl">
      <div className="tl">
        <button type="button" className="b pri" style={{ height: 34 }} onClick={() => void t.create(selStart)}>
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
          <p style={{ margin: "9px 0 0" }}>
            <b>Comece pelos bytes.</b> Selecione um trecho com o mouse e clique em <b>Criar campo da seleção</b>. Tipo e tamanho
            são sugeridos.
          </p>
        ) : (
          <>
            <div className="rw">
              <input
                value={name}
                aria-label="Nome do template"
                style={{ fontWeight: 600, flex: "1 1 170px" }}
                onChange={(e) => setName(e.target.value)}
                onBlur={() => {
                  const next = name.trim() || "Sem nome";
                  if (next !== row.name) void t.save(row, next, table ? toKsy(next, table) : row.source);
                }}
              />
              <button type="button" className={`b ${inUse ? "on" : ""}`} onClick={() => void t.apply(inUse ? null : row.id)}>
                {inUse ? "Em uso" : "Usar neste arquivo"}
              </button>
              <button type="button" className="b" disabled={textOnly} onClick={() => setAsText((v) => !v)}>
                {asText || textOnly ? "Ver como tabela" : "Ver como .ksy"}
              </button>
              <button type="button" className="b" onClick={() => downloadKsy(row.name, row.source)}>
                Baixar .ksy
              </button>
            </div>
            <div className="rw">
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
                  disabled={!!table && !table.fields.length}
                  title={table && !table.fields.length ? "Crie ao menos um campo" : undefined}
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
            {row.status === "returned" && row.review_note ? (
              <p className="hx-banner warn" style={{ margin: "0 0 8px" }}>
                Devolvido pelo administrador: {row.review_note}
              </p>
            ) : null}
            {t.applyError && inUse ? (
              <p className="hx-banner err" role="alert" style={{ margin: "0 0 8px" }}>
                {t.applyError}
              </p>
            ) : null}
            {t.stopReason && inUse ? (
              <p className="hx-banner warn" role="status" style={{ margin: "0 0 8px" }}>
                Leitura incompleta: {t.stopReason}
              </p>
            ) : null}
            {!editable ? <p className="mut">Template de outro autor, ainda não aprovado: só leitura.</p> : null}
            <fieldset disabled={!editable} style={{ border: 0, padding: 0, margin: 0, minWidth: 0 }}>
            {asText || textOnly ? (
              <>
                {textOnly ? <p className="mut">Este template usa recursos fora da tabela. Edite em texto.</p> : null}
                <textarea
                  rows={16}
                  spellCheck={false}
                  aria-label="Texto do template"
                  value={text}
                  onChange={(e) => setText(e.target.value)}
                  style={{ width: "100%", font: "13px/1.5 var(--mono)" }}
                />
                <button type="button" className="b" style={{ marginTop: 6 }} onClick={() => void t.save(row, name || row.name, text)}>
                  Aplicar texto
                </button>
              </>
            ) : table ? (
              <>
                <div className="rw">
                  <label>
                    Começa em{" "}
                    <input
                      className="m"
                      key={`s${table.start}`}
                      defaultValue={`0x${hx(table.start, 1)}`}
                      style={{ width: 96 }}
                      onBlur={(e) => {
                        const v = Number(e.target.value.trim());
                        if (!Number.isInteger(v) || v < 0 || v >= size) {
                          e.target.value = `0x${hx(table.start, 1)}`;
                          return;
                        }
                        if (v !== table.start) update((d) => (d.start = v));
                      }}
                    />
                  </label>
                  <label>
                    Repetir{" "}
                    <input
                      type="number"
                      min={1}
                      max={MAX_REPEAT}
                      key={`r${table.rep}`}
                      defaultValue={table.rep}
                      style={{ width: 72 }}
                      onBlur={(e) => {
                        const v = Math.min(MAX_REPEAT, Math.max(1, Math.floor(Number(e.target.value) || 1)));
                        if (v !== table.rep) update((d) => (d.rep = v));
                      }}
                    />{" "}
                    vezes
                  </label>
                  <select
                    aria-label="Ordem dos bytes"
                    value={table.le ? "1" : "0"}
                    onChange={(e) => update((d) => (d.le = e.target.value === "1"))}
                  >
                    <option value="1">Little-endian</option>
                    <option value="0">Big-endian</option>
                  </select>
                </div>
                {table.fields.length ? (
                  <div style={{ overflowX: "auto" }}>
                    <table style={{ minWidth: 520 }}>
                      <thead>
                        <tr>
                          <th />
                          <th>Campo</th>
                          <th>Tipo</th>
                          <th>Bytes</th>
                          <th>Valor lido</th>
                          <th />
                        </tr>
                      </thead>
                      <tbody>
                        {table.fields.map((f, i) => {
                          const n = fieldSize(f);
                          const at = offset;
                          offset += n;
                          const data = at + n <= size ? bytes.slice(at, n) : new Uint8Array(0);
                          return (
                            <tr key={`${i}-${f.id}`}>
                              <td>
                                <span className="sw" style={{ display: "inline-block", background: `var(${FIELD_COLORS[i % FIELD_COLORS.length]})` }} />
                              </td>
                              <td>
                                <input
                                  data-k="id"
                                  key={f.id}
                                  defaultValue={f.id}
                                  aria-label="Nome do campo"
                                  onBlur={(e) => {
                                    const v = e.target.value.trim().replace(/[^\w]/g, "_") || "campo";
                                    if (v !== f.id) update((d) => (d.fields[i].id = v));
                                  }}
                                />
                              </td>
                              <td>
                                <select
                                  aria-label="Tipo"
                                  value={f.ty}
                                  onChange={(e) =>
                                    update((d) => {
                                      const ty = e.target.value as FieldType;
                                      if (!TYPE_SIZE[ty]) d.fields[i].n = fieldSize(d.fields[i]);
                                      d.fields[i].ty = ty;
                                    })
                                  }
                                >
                                  {(Object.keys(TYPE_NAME) as FieldType[]).map((k) => (
                                    <option key={k} value={k}>
                                      {TYPE_NAME[k]}
                                    </option>
                                  ))}
                                </select>
                              </td>
                              <td style={{ width: 76 }}>
                                <input
                                  type="number"
                                  min={1}
                                  key={`${f.id}-${n}`}
                                  defaultValue={n}
                                  disabled={!!TYPE_SIZE[f.ty]}
                                  aria-label="Bytes"
                                  onBlur={(e) => {
                                    const v = Math.max(1, Math.floor(Number(e.target.value) || 1));
                                    if (v !== n) update((d) => (d.fields[i].n = v));
                                  }}
                                />
                              </td>
                              <td className="m">{readValue(f.ty, data, table.le).slice(0, 40)}</td>
                              <td>
                                <button type="button" className="b" onClick={() => update((d) => d.fields.splice(i, 1))}>
                                  Remover
                                </button>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                ) : null}
                <p style={{ margin: "9px 0 0" }}>
                  {table.fields.length ? "Para acrescentar, selecione" : <b>Comece pelos bytes.</b>}{" "}
                  {table.fields.length ? "" : "Selecione "}um trecho com o mouse e clique em <b>Criar campo da seleção</b>. Tipo e
                  tamanho são sugeridos.
                </p>
              </>
            ) : null}
            </fieldset>
          </>
        )}
      </div>
    </div>
  );
}
