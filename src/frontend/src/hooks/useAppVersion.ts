import { useEffect, useState } from "react";
import { fetchAppVersion, formatAppVersionLabel } from "@/services/health";

let cachedVersion: string | null = null;
let inflight: Promise<string> | null = null;

function loadVersion(): Promise<string> {
  if (cachedVersion) return Promise.resolve(cachedVersion);
  if (!inflight) {
    inflight = fetchAppVersion()
      .then((v) => {
        cachedVersion = v;
        return v;
      })
      .finally(() => {
        inflight = null;
      });
  }
  return inflight;
}

/** Versão da instância (API /health, com cache de sessão). */
export function useAppVersion(): { version: string; label: string; ready: boolean } {
  const [version, setVersion] = useState(cachedVersion || "");
  const [ready, setReady] = useState(cachedVersion != null);

  useEffect(() => {
    let cancelled = false;
    void loadVersion().then((v) => {
      if (cancelled) return;
      setVersion(v);
      setReady(true);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  return {
    version,
    label: version ? formatAppVersionLabel(version) : "",
    ready,
  };
}
