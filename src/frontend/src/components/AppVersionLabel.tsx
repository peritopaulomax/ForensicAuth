import { useAppVersion } from "@/hooks/useAppVersion";

interface Props {
  className?: string;
  /** Quando true, reserva espaço mesmo antes do /health responder. */
  reserveSpace?: boolean;
}

/** Rótulo discreto com a versão da instância (fonte: GET /health). */
export default function AppVersionLabel({ className, reserveSpace = true }: Props) {
  const { label, version, ready } = useAppVersion();
  if (!ready && !reserveSpace) return null;
  if (!label) return reserveSpace ? <span className={className} aria-hidden="true" /> : null;

  return (
    <span
      className={className}
      title={version ? `Versao da instancia: ${version} (API /health)` : undefined}
      data-testid="app-version"
    >
      {label}
    </span>
  );
}
