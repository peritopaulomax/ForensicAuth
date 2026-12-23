import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  compareStructure,
  getRangeStats,
  getTimeline,
  materializeProof,
  toHexError,
  type Annotation,
  type CoverageRegion,
  type FileProfile,
  type HexInfo,
  type Nature,
  type OverlayField,
  type ProofResult,
  type RepeatResult,
  type StructureComparison,
  type Timeline,
  type UnitChange,
} from "../hexApi";
import type { ByteCache, OverlayCache } from "../hexData";
import { N, NATURE_TEXT, T, fieldColor, hx } from "../hexFormat";

type Draw = (x: CanvasRenderingContext2D, w: number, h: number, col: (name: string) => string) => void;

/** Canvas nítido em qualquer densidade, redesenhado quando muda de largura. */
function Chart({ draw, onPick, label }: { draw: Draw; onPick: (fx: number) => void; label: string }) {
  const ref = useRef<HTMLCanvasElement>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const c = ref.current;
    if (!c) return;
    const ro = new ResizeObserver(() => setWidth(c.clientWidth));
    ro.observe(c);
    return () => ro.disconnect();
  }, []);
  useEffect(() => {
    const c = ref.current;
    if (!c || !c.clientWidth) return;
    const w = c.clientWidth;
    const h = c.clientHeight;
    const r = window.devicePixelRatio || 1;
    c.width = w * r;
    c.height = h * r;
    const x = c.getContext("2d");
    if (!x) return;
    x.scale(r, r);
    const css = getComputedStyle(c);
    const col = (name: string) => css.getPropertyValue(name).trim() || "#888";
    x.clearRect(0, 0, w, h);
    draw(x, w, h, col);
  }, [draw, width]);
  return (
    <canvas
      ref={ref}
      className="ch"
      aria-label={label}
      onClick={(e) => {
        const w = e.currentTarget.clientWidth;
        if (w) onPick(Math.min(0.999999, Math.max(0, e.nativeEvent.offsetX / w)));
      }}
    />
  );
}

/** O leitor dá o rótulo no plural ("pacotes de áudio"). */
const singular = (label: string) => label.replace(/^(\S+?)s(\s|$)/, "$1$2");

const dump = (bytes: ByteCache, o: number, n: number) => {
  let s = "";
  for (let i = 0; i < n; i += 8) {
    const row = bytes.slice(o + i, 8);
    s += `${hx(o + i, 6)}  ${row ? Array.from(row, (b) => hx(b, 2)).join(" ") : "··"}\n`;
  }
  return s;
};

/* Linha do tempo */

export function TimelineTab({
  evidenceId,
  sel,
  repeats,
  onPick,
}: {
  evidenceId: string;
  sel: [number, number];
  repeats: RepeatResult | null;
  onPick: (nodeId: number, offset: number) => void;
}) {
  const [data, setData] = useState<Timeline | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    setData(null);
    getTimeline(evidenceId)
      .then((t) => live && setData(t))
      .catch((err) => live && setError(toHexError(err).message));
    return () => {
      live = false;
    };
  }, [evidenceId]);

  // Repetições já têm o fundo rosa; o traço vermelho fica para os demais achados.
  const redSpans = useMemo(
    () => (data?.finding_spans ?? []).filter((f) => f.code !== "OPUS_REPEAT" && f.code !== "OPUS_PERIODIC"),
    [data],
  );
  const draw = useCallback<Draw>(
    (x, w, h, col) => {
      if (!data?.units.length) return;
      const total = data.duration || data.units[data.units.length - 1].time + data.units[data.units.length - 1].duration || 1;
      const X = (t: number) => (t / total) * w;
      const bh = h - 20;
      const mx = Math.max(1, ...data.units.map((u) => u.size));
      x.fillStyle = col("--c-toc");
      for (const r of repeats?.repeats ?? [])
        for (const o of r.occurrences) if (o.time != null) x.fillRect(X(o.time), 0, Math.max(1, X(r.duration)), bh);
      for (const u of data.units) {
        const hit = u.offset <= sel[1] && u.offset + u.bytes > sel[0];
        x.fillStyle = col(hit ? "--sel" : "--ac");
        const y = (u.size / mx) * (bh - 6);
        x.fillRect(X(u.time), bh - y, Math.max(1, X(u.duration) - 0.6), y);
        if (hit) x.fillRect(X(u.time), 0, 1.5, bh);
      }
      x.fillStyle = col("--red");
      for (const f of redSpans) x.fillRect(X(f.start), bh, Math.max(2, X(f.end - f.start)), 4);
      x.fillStyle = col("--mut");
      x.font = '13px "DM Sans",sans-serif';
      const step = Math.max(w < 600 ? 4 : 2, 2 * Math.ceil(total / (w / 60) / 2));
      for (let s = 0; s < total; s += step) x.fillText(`${s} s`, X(s), h - 2);
    },
    [data, sel, repeats, redSpans],
  );

  if (error) return <span className="mut">{error}</span>;
  if (!data) return <span className="mut">Carregando a linha do tempo…</span>;
  if (!data.units.length) return <span className="mut">Sem linha do tempo: {data.precision}.</span>;
  const label = data.unit_label || "unidades";
  return (
    <>
      <div className="rw">
        <span>
          Cada barra é {data.reduced ? `um grupo de ${N(data.bucket ?? 1)} ${label}` : `um ${singular(label)}`}. Altura é o tamanho em
          bytes.
          Clique para ir ao byte.
        </span>
        <span className="mut">Precisão: a do {singular(label)}</span>
      </div>
      <Chart
        label="Linha do tempo"
        draw={draw}
        onPick={(fx) => {
          const total = data.duration || 1;
          const t = fx * total;
          const u = data.units.find((v) => t < v.time + v.duration) ?? data.units[data.units.length - 1];
          onPick(u.node_id, u.offset);
        }}
      />
      {repeats?.repeats.length || redSpans.length ? (
        <div className="mut">
          {repeats?.repeats.length ? `Fundo rosa: ${label} repetidos. ` : ""}
          {redSpans.length ? "Traço vermelho: trecho com outro achado, como CRC que não confere." : ""}
        </div>
      ) : null}
    </>
  );
}

/* Entropia */

export function EntropyTab({
  profile,
  regions,
  onPick,
}: {
  profile: FileProfile | null;
  regions: CoverageRegion[];
  onPick: (a: number, b: number) => void;
}) {
  const unknownAt = useCallback(
    (o: number) => {
      let lo = 0;
      let hi = regions.length - 1;
      while (lo <= hi) {
        const mid = (lo + hi) >> 1;
        const r = regions[mid];
        if (o < r.start) hi = mid - 1;
        else if (o >= r.start + r.length) lo = mid + 1;
        else return r.status === "unknown" || r.status === "unreferenced";
      }
      return false;
    },
    [regions],
  );
  const draw = useCallback<Draw>(
    (x, w, h, col) => {
      if (!profile) return;
      const n = profile.entropy.length;
      profile.entropy.forEach((e, i) => {
        x.fillStyle = col(unknownAt(i * profile.block + (profile.block >> 1)) ? "--red" : "--ac");
        const y = (e / 8) * (h - 4);
        x.fillRect((i * w) / n, h - y, Math.max(1, w / n - 1), y);
      });
      const ref = h - (profile.random_reference.mean / 8) * (h - 4);
      x.strokeStyle = col("--ink");
      x.setLineDash([5, 4]);
      x.beginPath();
      x.moveTo(0, ref);
      x.lineTo(w, ref);
      x.stroke();
    },
    [profile, unknownAt],
  );
  if (!profile) return <span className="mut">Calculando a entropia do arquivo…</span>;
  const mean = profile.random_reference.mean.toFixed(2).replace(".", ",");
  return (
    <>
      <div className="rw">
        <span>
          Blocos de {N(profile.block)} bytes, em bits por byte. A linha tracejada é o esperado para dados aleatórios neste tamanho:{" "}
          {profile.random_reference.approximate ? "cerca de " : ""}
          {mean}.
        </span>
      </div>
      <Chart
        label="Entropia por bloco"
        draw={draw}
        onPick={(fx) => {
          const o = Math.floor(fx * profile.entropy.length) * profile.block;
          onPick(o, Math.min(o + profile.block, profile.file_size) - 1);
        }}
      />
      <div className="mut">
        Barras vermelhas: bytes não identificados. Áudio comprimido normalmente fica perto da linha. Entropia localiza regiões, não prova
        edição.
      </div>
    </>
  );
}

/* Histograma */

export function HistogramTab({
  evidenceId,
  profile,
  sel,
  hv,
  onHv,
}: {
  evidenceId: string;
  profile: FileProfile | null;
  sel: [number, number];
  hv: number;
  onHv: (v: number) => void;
}) {
  const [scope, setScope] = useState<"all" | "sel">("all");
  const [selCounts, setSelCounts] = useState<{ key: string; counts: number[] | null; error: string } | null>(null);
  const key = `${sel[0]}:${sel[1]}`;
  useEffect(() => {
    if (scope !== "sel" || selCounts?.key === key) return;
    let live = true;
    setSelCounts({ key, counts: null, error: "" });
    getRangeStats(evidenceId, sel[0], sel[1] - sel[0] + 1)
      .then((h) => live && setSelCounts({ key, counts: h.counts, error: "" }))
      .catch((err) => live && setSelCounts({ key, counts: null, error: toHexError(err).message }));
    return () => {
      live = false;
    };
  }, [scope, key, evidenceId, sel, selCounts?.key]);
  const counts = scope === "all" ? profile?.histogram.counts ?? null : selCounts?.key === key ? selCounts.counts : null;
  const draw = useCallback<Draw>(
    (x, w, h, col) => {
      if (!counts) return;
      const mx = Math.max(1, ...counts);
      counts.forEach((v, i) => {
        x.fillStyle = col(i === hv ? "--amb" : "--ac");
        const y = (v / mx) * (h - 4);
        x.fillRect((i * w) / 256, h - y, Math.max(1, w / 256 - 0.7), y);
      });
    },
    [counts, hv],
  );
  return (
    <>
      <div className="rw">
        <button type="button" className={`b ${scope === "all" ? "on" : ""}`} onClick={() => setScope("all")}>
          Arquivo
        </button>
        <button type="button" className={`b ${scope === "sel" ? "on" : ""}`} onClick={() => setScope("sel")}>
          Seleção
        </button>
        <span>
          {hv < 0
            ? "Clique em uma barra para destacar o valor nos bytes."
            : `Valor ${hx(hv, 2)}: ${counts ? N(counts[hv]) : "…"} ocorrências. Clique de novo para limpar.`}
        </span>
      </div>
      {scope === "sel" && selCounts?.error ? (
        <span className="mut">{selCounts.error}</span>
      ) : counts ? (
        <>
          <Chart label="Histograma de bytes" draw={draw} onPick={(fx) => onHv(Math.floor(fx * 256))} />
          <div className="mut" style={{ display: "flex", justifyContent: "space-between" }}>
            <span>00</span>
            <span>40</span>
            <span>80</span>
            <span>C0</span>
            <span>FF</span>
          </div>
        </>
      ) : (
        <span className="mut">Contando bytes…</span>
      )}
    </>
  );
}

/* Repetições */

export function RepeatsTab({
  result,
  error,
  progress,
  bytes,
  version,
  onRange,
}: {
  result: RepeatResult | null;
  error: string;
  progress: number | null;
  bytes: ByteCache;
  version: number;
  onRange: (a: number, b: number) => void;
}) {
  useEffect(() => {
    for (const r of result?.repeats ?? []) for (const o of r.occurrences) void bytes.ensure(o.offset, o.offset + 32).catch(() => undefined);
  }, [result, bytes]);
  void version;
  if (error) return <span className="mut">{error}</span>;
  if (!result)
    return (
      <span className="mut">
        Procurando trechos repetidos{progress != null ? ` (${Math.round(progress * 100)}%)` : ""}…
      </span>
    );
  const unit = result.unit_label || "unidades";
  if (!result.repeats.length && !result.periodic.length)
    return (
      <>
        Nenhuma sequência repetida de {unit}. Isso não exclui cópia: a recodificação elimina esse vestígio.{" "}
        <span className="mut">Filtro: {result.filter.replace(/\.$/, "")}.</span>
      </>
    );
  const at = (time: number | null, offset: number) => (time != null ? T(time) : hx(offset, 5));
  return (
    <>
      {result.repeats.map((r, i) => (
        <div key={`c${i}`} style={{ marginBottom: 12 }}>
          <p style={{ margin: "0 0 8px" }}>
            <b>
              {N(r.count)} {unit} seguidos, idênticos byte a byte, em {r.occurrences.length} posições.
            </b>{" "}
            {r.duration ? `São ${T(r.duration)} de áudio. ` : ""}
            <span className="mut">
              Filtro: {(r.filter || result.filter).replace(/\.$/, "")}. A recodificação elimina esse vestígio: não achar repetição não exclui cópia.
            </span>
          </p>
          <div className="duo">
            {r.occurrences.map((o, k) => (
              <div key={o.offset}>
                <div className="rw" style={{ margin: 0 }}>
                  <b>
                    {k === 0 ? "Primeira" : k === 1 ? "Segunda" : k === 2 ? "Terceira" : `${k + 1}ª`}: {at(o.time, o.offset)}
                  </b>
                  <button type="button" className="b" onClick={() => onRange(o.offset, o.end - 1)}>
                    Selecionar trecho
                  </button>
                </div>
                <pre>{dump(bytes, o.offset, 32)}</pre>
              </div>
            ))}
          </div>
        </div>
      ))}
      {result.periodic.length ? (
        <>
          <p style={{ margin: "4px 0 6px" }}>
            <b>Padrões periódicos.</b>{" "}
            <span className="mut">
              A mesma sequência volta seguida, sem conteúdo diferente entre as voltas. É comum em silêncio ou tom constante e não indica
              cópia por si só.
            </span>
          </p>
          <table>
            <thead>
              <tr>
                <th>Início</th>
                <th>Período</th>
                <th>Voltas</th>
                <th>Duração</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {result.periodic.map((p, i) => (
                <tr key={`p${i}`}>
                  <td className="m">{at(p.start.time, p.start.offset)}</td>
                  <td>
                    {N(p.period_units)} {unit}{p.period_s != null ? ` (${T(p.period_s)})` : ""}
                  </td>
                  <td>
                    {N(p.repetitions)}
                    {p.partial ? " e trechos parciais" : ""}
                  </td>
                  <td>{p.duration ? T(p.duration) : ""}</td>
                  <td>
                    <button type="button" className="b" onClick={() => onRange(p.start.offset, p.end.end - 1)}>
                      Selecionar trecho
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      ) : null}
      {result.limit_reached ? <p className="mut">Limite de resultados atingido: há mais repetições do que as listadas.</p> : null}
    </>
  );
}

/* Comparação */

const show = (v: unknown) => (v == null ? "ausente" : typeof v === "number" ? N(v) : String(v));

const UNIT_OP: Record<UnitChange["op"], (c: UnitChange, reference: string) => string> = {
  inserted: (c, reference) =>
    `${c.a_label} inserida${c.copy_of ? ` — mesma carga de ${c.copy_of.label} de ${reference}` : ` — não existe em ${reference}`}`,
  removed: (c, reference) => `${c.b_label} de ${reference} ausente`,
  changed: (c) => (c.a_label === c.b_label ? `${c.a_label} alterada` : `${c.a_label} alterada (${c.b_label} no padrão)`),
  shifted: (c) => `${c.a_label} deslocada (${c.b_label} no padrão)`,
};

export function CompareTab({
  evidenceId,
  name,
  evidences,
  onRange,
}: {
  evidenceId: string;
  name: string;
  evidences: { id: string; name: string }[];
  onRange: (a: number, b: number) => void;
}) {
  const others = evidences.filter((e) => e.id !== evidenceId);
  const [ref, setRef] = useState(others[0]?.id ?? "");
  const [state, setState] = useState<{ progress: number | null; result: StructureComparison | null; error: string }>({
    progress: null,
    result: null,
    error: "",
  });
  const handle = useRef<{ cancel: () => void } | null>(null);
  useEffect(() => () => handle.current?.cancel(), []);
  useEffect(() => {
    if (!ref && others[0]) setRef(others[0].id);
  }, [ref, others]);
  const run = () => {
    handle.current?.cancel();
    setState({ progress: 0, result: null, error: "" });
    const h = compareStructure(evidenceId, ref, (job) => setState((s) => ({ ...s, progress: job.progress })));
    handle.current = h;
    h.promise
      .then((result) => setState({ progress: null, result, error: "" }))
      .catch((err) => setState({ progress: null, result: null, error: toHexError(err).message }));
  };
  if (!others.length) return <span className="mut">O caso não tem outra evidência para comparar.</span>;
  const cmp = state.result?.comparisons[0];
  const res = cmp?.result;
  const realDiffs = (res?.field_differences ?? []).filter((d) => !d.consequence);
  const shiftDiffs = (res?.field_differences ?? []).filter((d) => d.consequence);
  const shiftFields = [...new Set(shiftDiffs.map((d) => d.path.split(" › ").pop()?.split(" ↔")[0]))].join(", ");
  return (
    <>
      <div className="rw">
        <span>Comparação de estrutura com páginas, quadros e caixas alinhados.</span>
        <select aria-label="Evidência de referência" value={ref} onChange={(e) => setRef(e.target.value)}>
          {others.map((e) => (
            <option key={e.id} value={e.id}>
              {e.name}
            </option>
          ))}
        </select>
        <button type="button" className="b" onClick={run} disabled={state.progress != null || !ref}>
          {state.progress != null ? `Comparando ${Math.round(state.progress * 100)}%` : "Comparar"}
        </button>
        {res?.first_difference != null ? (
          <button type="button" className="b" onClick={() => onRange(res.first_difference!, res.first_difference!)}>
            Primeiro byte diferente: {hx(res.first_difference, 5)}
          </button>
        ) : null}
      </div>
      {state.error ? <p className="mut">{state.error}</p> : null}
      {res ? (
        <>
          <table>
            <thead>
              <tr>
                <th>Campo</th>
                <th>{name}</th>
                <th>{cmp.reference_name}</th>
              </tr>
            </thead>
            <tbody>
              {res.summary_rows.map((r) => (
                <tr key={r.key} className={r.different ? "df" : ""}>
                  <td>{r.label}</td>
                  <td>{show(r.a)}</td>
                  <td>{show(r.b)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {res.unit_counts ? (
            <div data-testid="hex-compare-units">
              <p style={{ margin: "10px 0 4px" }}>
                <b>Unidades alinhadas</b>{" "}
                <span className="mut">
                  {[
                    `${N(res.unit_counts.equal)} iguais`,
                    res.unit_counts.inserted ? `${N(res.unit_counts.inserted)} inserida(s) em ${name}` : "",
                    res.unit_counts.removed ? `${N(res.unit_counts.removed)} ausente(s) em ${name}` : "",
                    res.unit_counts.changed ? `${N(res.unit_counts.changed)} alterada(s)` : "",
                    res.unit_counts.shifted ? `${N(res.unit_counts.shifted)} deslocada(s)` : "",
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </span>
              </p>
              {(res.unit_changes ?? []).some((c) => c.op !== "shifted") ? (
                <table>
                  <tbody>
                    {(res.unit_changes ?? [])
                      .filter((c) => c.op !== "shifted")
                      .slice(0, 200)
                      .map((c, i) => (
                        <tr key={`${c.op}-${i}`} className="df">
                          <td>
                            {c.a_offset != null || c.b_offset != null ? (
                              <button
                                type="button"
                                className="b m"
                                disabled={c.a_offset == null}
                                onClick={() => c.a_offset != null && onRange(c.a_offset, c.a_offset + Math.max(0, (c.a_length ?? 1) - 1))}
                              >
                                {hx(c.a_offset ?? c.b_offset ?? 0, 6)}
                              </button>
                            ) : null}{" "}
                            {UNIT_OP[c.op](c, cmp.reference_name)}
                          </td>
                          <td>{c.a_length != null ? `${N(c.a_length)} bytes` : "—"}</td>
                          <td>{c.b_length != null ? `${N(c.b_length)} bytes` : "—"}</td>
                        </tr>
                      ))}
                  </tbody>
                </table>
              ) : null}
            </div>
          ) : null}
          {realDiffs.length ? (
            <>
              <p style={{ margin: "10px 0 4px" }}>
                <b>Campos diferentes</b> <span className="mut">({N(realDiffs.length)})</span>
              </p>
              <table>
                <tbody>
                  {realDiffs.slice(0, 200).map((d, i) => (
                    <tr key={`${d.path}-${i}`} className="df">
                      <td>
                        {d.a_offset != null ? (
                          <button type="button" className="b m" onClick={() => onRange(d.a_offset!, d.a_offset!)}>
                            {hx(d.a_offset, 6)}
                          </button>
                        ) : null}{" "}
                        {d.path}
                      </td>
                      <td>{show(d.a)}</td>
                      <td>{show(d.b)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          ) : null}
          {shiftDiffs.length ? (
            <details style={{ margin: "8px 0" }}>
              <summary>
                Consequências da inserção ou remoção: {N(shiftDiffs.length)} campo(s) em{" "}
                {N(res.unit_counts?.shifted ?? 0)} unidade(s) com a mesma carga ({shiftFields})
              </summary>
              <table>
                <tbody>
                  {shiftDiffs.slice(0, 200).map((d, i) => (
                    <tr key={`${d.path}-c${i}`}>
                      <td>
                        {d.a_offset != null ? (
                          <button type="button" className="b m" onClick={() => onRange(d.a_offset!, d.a_offset!)}>
                            {hx(d.a_offset, 6)}
                          </button>
                        ) : null}{" "}
                        {d.path}
                      </td>
                      <td>{show(d.a)}</td>
                      <td>{show(d.b)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </details>
          ) : null}
          {res.note || res.partial ? <p className="mut">{res.partial ? "Comparação parcial. " : ""}{res.note}</p> : null}
        </>
      ) : null}
    </>
  );
}

/* Marcações */

export function MarksTab({
  marks,
  sel,
  readOnly,
  defaultTitle,
  onAdd,
  onRemove,
  onRange,
}: {
  marks: Annotation[];
  sel: [number, number];
  readOnly: boolean;
  defaultTitle: string;
  onAdd: (title: string, nature: Nature) => Promise<boolean>;
  onRemove: (m: Annotation) => void;
  onRange: (a: number, b: number) => void;
}) {
  const [title, setTitle] = useState("");
  const [nature, setNature] = useState<Nature>("fact");
  return (
    <>
      {readOnly ? (
        <p className="mut" style={{ marginTop: 0 }}>
          Caso fechado: marcações não são gravadas.
        </p>
      ) : (
        <form
          className="rw"
          onSubmit={(e) => {
            e.preventDefault();
            void onAdd(title.trim() || defaultTitle || "Trecho", nature).then((ok) => ok && setTitle(""));
          }}
        >
          <input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="Título da marcação"
            aria-label="Título da marcação"
            style={{ flex: "1 1 180px" }}
          />
          <select aria-label="Natureza" value={nature} onChange={(e) => setNature(e.target.value as Nature)}>
            <option value="fact">Fato</option>
            <option value="interpretation">Interpretação</option>
            <option value="hypothesis">Hipótese</option>
          </select>
          <button type="submit" className="b">
            Marcar {N(sel[1] - sel[0] + 1)} byte(s) em {hx(sel[0], 5)}
          </button>
        </form>
      )}
      {marks.map((m) => {
        const [a, n] = m.ranges[0] ?? [0, 1];
        return (
          <div className="fd" key={m.thread_id}>
            <span className="bd">{NATURE_TEXT[m.nature] ?? m.nature}</span>
            <b>{m.title}</b>
            <span className="rw" style={{ margin: 0 }}>
              <button type="button" className="b" onClick={() => onRange(a, a + n - 1)}>
                {hx(a, 5)}
              </button>
              {readOnly ? null : (
                <button type="button" className="b" onClick={() => onRemove(m)}>
                  Remover
                </button>
              )}
            </span>
          </div>
        );
      })}
    </>
  );
}

/* Quadro de prova */

const FIG_BYTES = 256;

export function ProofTab({
  info,
  sel,
  bytes,
  overlay,
  version,
  fieldAt,
  template,
  readOnly,
  say,
}: {
  info: HexInfo;
  sel: [number, number];
  bytes: ByteCache;
  overlay: OverlayCache | null;
  version: number;
  fieldAt: (o: number) => OverlayField | null;
  template: { id: string; name: string; approved: boolean } | null;
  readOnly: boolean;
  say: (text: string) => void;
}) {
  const [proof, setProof] = useState<[number, number]>(sel);
  const [made, setMade] = useState<ProofResult | null>(null);
  const [busy, setBusy] = useState(false);
  const size = info.file_size;
  const a = proof[0] - (proof[0] % 16);
  const z = Math.min(proof[1], a + FIG_BYTES - 1, size - 1);
  const cut = proof[1] > z;
  const last = Math.min(z | 15, size - 1);
  useEffect(() => {
    void bytes.ensure(a, last + 1).catch(() => undefined);
    void overlay?.ensure(a, last + 1).catch(() => undefined);
  }, [a, last, bytes, overlay]);
  useEffect(() => setMade(null), [proof, template?.id]);
  void version;

  const rows: React.ReactNode[] = [];
  const legend = new Map<number, OverlayField>();
  for (let r = a; r <= z; r += 16) {
    const cells: React.ReactNode[] = [];
    const text: React.ReactNode[] = [];
    for (let i = 0; i < 16; i++) {
      const o = r + i;
      if (o >= size) break;
      const b = bytes.byte(o);
      const f = fieldAt(o);
      if (f && o <= z && !legend.has(f.id)) legend.set(f.id, f);
      const style = f ? { backgroundColor: fieldColor(f.category, f.status, f.unit?.index) } : undefined;
      text.push(
        <u key={i} style={style}>
          {b === undefined ? " " : b > 31 && b < 127 ? String.fromCharCode(b) : "·"}
        </u>,
      );
      cells.push(
        <i
          key={i}
          className={i === 8 ? "x8" : ""}
          style={style}
        >
          {b === undefined ? "··" : hx(b, 2)}
        </i>,
      );
    }
    rows.push(
      <div className="row" key={r}>
        <span className="off">{hx(r, 8)}</span>
        <span>{cells}</span>
        <span className="asc">{text}</span>
      </div>,
    );
  }
  const items = [...legend.values()].slice(0, 14);
  const header = `${info.filename}\nSHA-256 ${info.sha256}\n${template ? `Template ${template.name} (${template.approved ? "aprovado" : "não aprovado"})\n` : ""}`;
  const clientText = () =>
    `${header}\n${dump(bytes, a, last - a + 1)}\n${items.map((f) => `${hx(f.ranges[0]?.[0] ?? a, 8)}  ${f.name}${f.display ? `: ${f.display}` : ""}`).join("\n")}`;

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(made?.text ?? clientText());
      say("Copiado");
    } catch {
      say("O navegador bloqueou a cópia");
    }
  };
  const generate = async () => {
    setBusy(true);
    try {
      const res = await materializeProof(info.evidence_id, proof[0], proof[1] - proof[0] + 1, template?.id);
      setMade(res);
      say("Quadro gravado em PNG e texto");
    } catch (err) {
      say(toHexError(err).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <div className="rw">
        <button type="button" className="b" onClick={() => setProof([...sel])}>
          Usar a seleção atual
        </button>
        <button type="button" className="b" onClick={() => void copy()}>
          Copiar em texto
        </button>
        <button type="button" className="b pri" onClick={() => void generate()} disabled={busy || readOnly}>
          {busy ? "Gerando…" : "Gerar PNG e texto"}
        </button>
        {readOnly ? <span className="mut">Caso fechado: o quadro não é gravado.</span> : null}
        {made ? (
          <span className="mut m" style={{ overflowWrap: "anywhere" }}>
            Gravado: {made.png} · {made.path}
          </span>
        ) : null}
      </div>
      <div id="fig">
        <b>{info.filename}</b>
        <div style={{ fontSize: 13, overflowWrap: "anywhere" }}>
          SHA-256 {info.sha256}
          <br />
          Trecho 0x{hx(a)} a 0x{hx(last)}
          {cut ? ` (cortado; a seleção continua até 0x${hx(proof[1])})` : ""} · leitor {info.format}, versão {info.reader_version}
          {template ? (
            <>
              {" "}
              · template {template.name}, <b>{template.approved ? "aprovado" : "não aprovado"}</b>
            </>
          ) : null}
        </div>
        <div id="figs" style={{ marginTop: 8 }}>
          {rows}
        </div>
        <ul>
          {items.map((f) => (
            <li key={f.id}>
              <span
                className={`sw${f.status === "unknown" || f.status === "unreferenced" ? " unk" : ""}`}
                style={{ display: "inline-block", backgroundColor: fieldColor(f.category, f.status, f.unit?.index) }}
              />{" "}
              <span className="m">{hx(f.ranges[0]?.[0] ?? a, 5)}</span> {f.name}
              {f.display ? `: ${f.display.slice(0, 44)}` : ""}
            </li>
          ))}
          {legend.size > 14 ? <li>e mais {legend.size - 14} campos</li> : null}
        </ul>
      </div>
    </>
  );
}
