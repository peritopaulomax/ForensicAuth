interface Props {
  cancelling: boolean;
  onStay: () => void;
  onOpenTab?: () => void;
  onLeave: (cancelJob: boolean) => void;
}

export default function AnalysisLeaveModal({ cancelling, onStay, onOpenTab, onLeave }: Props) {
  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="analysis-leave-title"
      style={{
        position: "fixed",
        inset: 0,
        background: "rgba(15, 23, 42, 0.45)",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        zIndex: 80,
        padding: "1rem",
      }}
    >
      <div
        style={{
          width: "min(520px, 100%)",
          background: "#fff",
          borderRadius: 10,
          padding: "1.1rem 1.2rem",
          boxShadow: "0 16px 40px rgba(15, 23, 42, 0.2)",
        }}
      >
        <h2 id="analysis-leave-title" style={{ margin: "0 0 0.5rem", fontSize: "1.05rem", color: "#1a1a2e" }}>
          Análise em processamento
        </h2>
        <p style={{ margin: "0 0 1rem", fontSize: "0.88rem", color: "#374151", lineHeight: 1.45 }}>
          Esta tela está acompanhando uma análise. Se você sair, o acompanhamento se perde. O job pode continuar no servidor e consumir processamento.
        </p>
        <div style={{ display: "flex", flexDirection: "column", gap: "0.45rem" }}>
          <button type="button" onClick={onStay} style={primaryButton}>
            Continuar esperando
          </button>
          {onOpenTab ? (
            <button type="button" onClick={onOpenTab} style={secondaryButton}>
              Abrir o destino em outra aba
            </button>
          ) : null}
          <button type="button" disabled={cancelling} onClick={() => onLeave(true)} style={dangerButton}>
            {cancelling ? "Cancelando…" : "Sair e cancelar o job"}
          </button>
          <button type="button" disabled={cancelling} onClick={() => onLeave(false)} style={secondaryButton}>
            Sair e deixar o job seguir
          </button>
        </div>
      </div>
    </div>
  );
}

const primaryButton = {
  padding: "0.55rem 0.75rem",
  border: "none",
  borderRadius: 6,
  background: "#1a1a2e",
  color: "#fff",
  cursor: "pointer",
  fontSize: "0.85rem",
} as const;

const secondaryButton = {
  padding: "0.55rem 0.75rem",
  border: "1px solid #d1d5db",
  borderRadius: 6,
  background: "#fff",
  color: "#1a1a2e",
  cursor: "pointer",
  fontSize: "0.85rem",
} as const;

const dangerButton = {
  padding: "0.55rem 0.75rem",
  border: "1px solid #fecaca",
  borderRadius: 6,
  background: "#fff",
  color: "#991b1b",
  cursor: "pointer",
  fontSize: "0.85rem",
} as const;
