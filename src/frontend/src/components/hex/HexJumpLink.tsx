import type { CSSProperties, MouseEvent, ReactNode } from "react";
import { Link } from "react-router-dom";
import { hexUrl, useOpenInHex, type HexOriginRequest } from "./hexNav";

/**
 * Abre o painel hexadecimal pelo roteador, sem recarregar a página. Com offset, seleciona o trecho.
 * Clique com Ctrl, Shift ou botão do meio segue o link normal (nova aba, sem origem: Voltar leva ao caso).
 */
export default function HexJumpLink({
  caseId,
  evidenceId,
  offset,
  length,
  origin,
  keep,
  children,
  className,
  style,
  title,
}: {
  caseId: string;
  evidenceId: string;
  offset?: number | null;
  length?: number | null;
  /** Nome da tela atual, mostrado no Voltar do painel. */
  origin: string;
  keep?: HexOriginRequest["keep"];
  children?: ReactNode;
  className?: string;
  style?: CSSProperties;
  title?: string;
}) {
  const open = useOpenInHex();
  const ranged = offset != null && offset >= 0;
  const to = hexUrl({ caseId, evidenceId, offset, length });
  const onClick = (event: MouseEvent<HTMLAnchorElement>) => {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    event.stopPropagation();
    open({ caseId, evidenceId, offset, length }, { label: origin, keep });
  };
  const text = children ?? (ranged ? "Ver nos bytes" : "Abrir no hexadecimal");
  const where = ranged
    ? `Abre o painel hexadecimal com ${length && length > 0 ? `${length.toLocaleString("pt-BR")} byte(s)` : "o byte"} a partir de ${offset}`
    : "Abre o arquivo no painel hexadecimal";
  return (
    <Link to={to} onClick={onClick} className={className} style={style} title={title ?? where} data-hex-jump="">
      {text}
    </Link>
  );
}
