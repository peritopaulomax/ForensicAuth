import axios from "axios";
import packageJson from "../../package.json";

export interface HealthResponse {
  status?: string;
  version?: string;
}

/** Versão embutida no frontend (fallback se /health falhar). */
export const FRONTEND_PACKAGE_VERSION = String(packageJson.version || "").trim();

/**
 * Versão oficial da instância: vem da API (`GET /health`).
 * Fallback local se a API estiver indisponível.
 */
export async function fetchAppVersion(): Promise<string> {
  try {
    const { data } = await axios.get<HealthResponse>("/health", {
      timeout: 5000,
      headers: { Accept: "application/json" },
    });
    const version = String(data?.version || "").trim();
    if (version) return version;
  } catch {
    // API offline ou proxy ausente — usa a versão do pacote do frontend.
  }
  return FRONTEND_PACKAGE_VERSION;
}

export function formatAppVersionLabel(version: string): string {
  const v = version.trim();
  if (!v) return "ForensicAuth";
  return v.startsWith("v") ? `ForensicAuth ${v}` : `ForensicAuth v${v}`;
}
