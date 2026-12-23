import { useCallback, useEffect, useState } from "react";
import { acknowledgeSystemAlert, listSystemAlerts, type SystemAlert } from "@/services/audit";

/** Alertas permanentes ao administrador (ex.: barreira de custódia ausente no startup). */
export default function SystemAlertsBanner() {
  const [alerts, setAlerts] = useState<SystemAlert[]>([]);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [busyId, setBusyId] = useState<string | null>(null);
  const [message, setMessage] = useState("");

  const load = useCallback(async () => {
    try {
      const data = await listSystemAlerts();
      setAlerts(data.alerts.filter((a) => !a.acknowledged_at));
    } catch {
      setAlerts([]);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function acknowledge(alert: SystemAlert) {
    setBusyId(alert.id);
    setMessage("");
    try {
      await acknowledgeSystemAlert(alert.id, (notes[alert.id] ?? "").trim());
      await load();
    } catch (err) {
      const detail =
        err && typeof err === "object" && "response" in err
          ? (err as { response?: { data?: { detail?: unknown } } }).response?.data?.detail
          : undefined;
      setMessage(typeof detail === "string" ? detail : "Erro ao registrar ciência");
    } finally {
      setBusyId(null);
    }
  }

  if (alerts.length === 0) return null;

  return (
    <div
      data-testid="system-alerts-banner"
      role="alert"
      style={{
        margin: "0 0 1rem",
        padding: "0.75rem 1rem",
        borderRadius: 6,
        background: "#fef2f2",
        border: "1px solid #fecaca",
        color: "#991b1b",
        fontSize: "0.85rem",
        display: "grid",
        gap: "0.6rem",
      }}
    >
      {alerts.map((alert) => (
        <div key={alert.id} style={{ display: "grid", gap: "0.35rem" }}>
          <span>
            <strong>Alerta do sistema</strong>
            {alert.created_at && ` (${new Date(alert.created_at).toLocaleString("pt-BR")})`}: {alert.message}
          </span>
          <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
            <input
              value={notes[alert.id] ?? ""}
              onChange={(e) => setNotes((prev) => ({ ...prev, [alert.id]: e.target.value }))}
              placeholder="O que foi verificado (ex.: auditoria comparada com o backup)"
              style={{ flex: "1 1 320px", padding: "0.35rem", borderRadius: 6, border: "1px solid #fecaca" }}
            />
            <button
              type="button"
              disabled={busyId === alert.id || (notes[alert.id] ?? "").trim().length < 10}
              onClick={() => acknowledge(alert)}
              style={{ padding: "0.35rem 0.75rem", borderRadius: 6, border: "none", background: "#991b1b", color: "#fff", cursor: "pointer" }}
            >
              Registrar ciência
            </button>
          </div>
        </div>
      ))}
      {message && <span>{message}</span>}
    </div>
  );
}
