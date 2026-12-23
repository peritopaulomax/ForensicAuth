import { useState } from "react";
import type { HexNode, PathItem } from "./hexApi";
import { N, STATUS_TEXT, T, hx } from "./hexFormat";

interface Props {
  node: HexNode | null;
  path: PathItem[];
  cur: number;
  /** Até 8 bytes a partir de `cur`, ou null enquanto não chegaram. */
  bytes: Uint8Array | null;
  loading: boolean;
  preparing: boolean;
}

const BIT_COLORS = ["var(--c-page)", "var(--c-tags)", "var(--c-head)", "var(--c-crc)", "var(--c-seg)", "var(--c-toc)"];

const utc = (seconds: number) => {
  const date = new Date(seconds * 1000);
  return Number.isNaN(date.getTime()) ? "fora do intervalo" : `${date.toISOString().slice(0, 19).replace("T", " ")} UTC`;
};

function valueRows(bytes: Uint8Array, le: boolean): [string, string][] {
  const n = bytes.length;
  const buf = new Uint8Array(8);
  buf.set(bytes.subarray(0, 8));
  const v = new DataView(buf.buffer);
  const rows: [string, string][] = [];
  const p = (label: string, need: number, fn: () => string | number) =>
    rows.push([label, n >= need ? String(fn()) : "fim do arquivo"]);
  p("u8", 1, () => v.getUint8(0));
  p("i8", 1, () => v.getInt8(0));
  p("u16", 2, () => N(v.getUint16(0, le)));
  p("i16", 2, () => N(v.getInt16(0, le)));
  p("u32", 4, () => N(v.getUint32(0, le)));
  p("i32", 4, () => N(v.getInt32(0, le)));
  p("u64", 8, () => v.getBigUint64(0, le).toLocaleString("pt-BR"));
  p("float32", 4, () => v.getFloat32(0, le).toPrecision(6));
  p("float64", 8, () => v.getFloat64(0, le).toPrecision(8));
  p("Data Unix", 4, () => utc(v.getUint32(0, le)));
  p("Data MP4", 4, () => utc(v.getUint32(0, le) - 2082844800));
  return rows;
}

/** Campo, valor, explicação, norma, tempo, bits e tabela de tipos. */
export default function FieldInspector({ node, path, cur, bytes, loading, preparing }: Props) {
  const [bigEndian, setBigEndian] = useState(false);
  const size = node ? node.ranges.reduce((s, r) => s + r[1], 0) : 0;
  const start = node?.ranges[0]?.[0] ?? 0;
  const groups = node?.bits?.groups;
  const firstByte = bytes && bytes.length ? bytes[0] : null;
  const showBits = !!(groups && firstByte != null && start === cur);
  const unknown = node && (node.status === "unknown" || node.status === "unreferenced");

  return (
    <section className="pane" aria-label="Inspetor">
      <div className="hx-ins">
        {node ? (
          <>
            <h2>{node.label}</h2>
            <div className="mut">
              {path
                .slice(1, -1)
                .map((p) => p.name)
                .join(" › ")}
            </div>
            {node.display ? <div className={`v${node.status === "invalid" ? " alta" : ""}`}>{node.display}</div> : null}
            {node.help ? <div>{node.help}</div> : null}
            <dl>
              <dt>Posição</dt>
              <dd className="m">
                0x{hx(start)} ({N(start)})
              </dd>
              <dt>Tamanho</dt>
              <dd>
                {N(size)} {size === 1 ? "byte" : "bytes"}{node.ranges.length > 1 ? ` em ${node.ranges.length} trechos` : ""}
              </dd>
              <dt>Situação</dt>
              <dd>
                {unknown ? <span className="sw unk" style={{ background: "var(--c-unk)", marginRight: 5 }} /> : null}
                {STATUS_TEXT[node.status] ?? "Campo interpretado"}
              </dd>
              {node.spec_ref ? (
                <>
                  <dt>Norma</dt>
                  <dd>{node.spec_ref}</dd>
                </>
              ) : null}
              {node.time != null ? (
                <>
                  <dt>Tempo</dt>
                  <dd>
                    {T(node.time)} a {T(node.time + (node.duration ?? 0))}
                  </dd>
                </>
              ) : null}
            </dl>
            {showBits && groups && firstByte != null ? (
              <>
                <h3>Bits</h3>
                <div className="bits">
                  {(() => {
                    const bits = firstByte.toString(2).padStart(8, "0").split("");
                    let at = 0;
                    const spans: React.ReactNode[] = [];
                    groups.forEach((g, gi) => {
                      for (let k = 0; k < g.bits; k++, at++) {
                        spans.push(
                          <span key={`b${at}`} style={{ background: BIT_COLORS[gi % BIT_COLORS.length] }}>
                            {bits[at]}
                          </span>,
                        );
                      }
                    });
                    return spans;
                  })()}
                  {groups.map((g, gi) => (
                    <em key={`e${gi}`} style={{ gridColumn: `span ${g.bits}` }}>
                      {g.label}
                    </em>
                  ))}
                </div>
              </>
            ) : null}
          </>
        ) : (
          <div className="mut">
            {preparing ? "Estrutura em preparação" : loading ? "Carregando o campo…" : "Nenhum campo nesta posição"}
          </div>
        )}
        <div className="rw" style={{ margin: "16px 0 5px" }}>
          <b>Valor na posição {hx(cur, 5)}</b>
          <button type="button" className="b" onClick={() => setBigEndian((v) => !v)}>
            {bigEndian ? "Big-endian" : "Little-endian"}
          </button>
        </div>
        {bytes ? (
          <>
            <table>
              <tbody>
                {valueRows(bytes, !bigEndian).map(([k, v]) => (
                  <tr key={k}>
                    <td>{k}</td>
                    <td>{v}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {!showBits && firstByte != null ? (
              <div className="m" style={{ marginTop: 8 }}>
                {firstByte.toString(2).padStart(8, "0")} <span className="mut">bits</span>
              </div>
            ) : null}
          </>
        ) : (
          <div className="mut">Lendo os bytes…</div>
        )}
      </div>
    </section>
  );
}
