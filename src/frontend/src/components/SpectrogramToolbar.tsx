import type { CSSProperties, ReactNode } from "react";

const iconBtn: CSSProperties = {
  display: "inline-flex",
  alignItems: "center",
  justifyContent: "center",
  width: 32,
  height: 32,
  padding: 0,
  border: "1px solid #d1d5db",
  borderRadius: 6,
  background: "#fff",
  color: "#1f2937",
  cursor: "pointer",
};

const groupStyle: CSSProperties = {
  display: "inline-flex",
  alignItems: "center",
  gap: 4,
};

function Icon({ children }: { children: ReactNode }) {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden>
      {children}
    </svg>
  );
}

function IconButton({
  label,
  title,
  onClick,
  disabled,
  pressed,
  emphasize,
  children,
}: {
  label: string;
  title: string;
  onClick: () => void;
  disabled?: boolean;
  pressed?: boolean;
  emphasize?: boolean;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={title}
      aria-pressed={pressed}
      disabled={disabled}
      onClick={onClick}
      style={{
        ...iconBtn,
        background: pressed || emphasize ? "#dbeafe" : "#fff",
        borderColor: pressed || emphasize ? "#93c5fd" : "#d1d5db",
        color: disabled ? "#9ca3af" : "#1f2937",
        cursor: disabled ? "not-allowed" : "pointer",
      }}
    >
      {children}
    </button>
  );
}

export function SpectrogramTransportBar({
  audioReady,
  playing,
  loop,
  hasSelection,
  waveMain,
  onSeekStart,
  onTogglePlay,
  onStop,
  onSeekEnd,
  onToggleLoop,
  onZoomIn,
  onZoomOut,
  onOverview,
  onZoomSelection,
  onClearSelection,
  onToggleLayout,
}: {
  audioReady: boolean;
  playing: boolean;
  loop: boolean;
  hasSelection: boolean;
  waveMain: boolean;
  onSeekStart: () => void;
  onTogglePlay: () => void;
  onStop: () => void;
  onSeekEnd: () => void;
  onToggleLoop: () => void;
  onZoomIn: () => void;
  onZoomOut: () => void;
  onOverview: () => void;
  onZoomSelection: () => void;
  onClearSelection: () => void;
  onToggleLayout: () => void;
}) {
  return (
    <>
      <div style={groupStyle} role="group" aria-label="Transporte">
        <IconButton label="Início" title="Início (Home)" onClick={onSeekStart} disabled={!audioReady}>
          <Icon>
            <path d="M6 5h2.2v14H6V5zm3.4 7 9.6 6.2V5.8L9.4 12z" />
          </Icon>
        </IconButton>
        <IconButton
          label={playing ? "Pausar" : "Reproduzir"}
          title={playing ? "Pausar (Espaço)" : "Reproduzir (Espaço)"}
          onClick={onTogglePlay}
          disabled={!audioReady}
          emphasize
        >
          {playing ? (
            <Icon>
              <path d="M7 5h3.4v14H7V5zm6.6 0H17v14h-3.4V5z" />
            </Icon>
          ) : (
            <Icon>
              <path d="M8 5.2v13.6L19 12 8 5.2z" />
            </Icon>
          )}
        </IconButton>
        <IconButton label="Parar" title="Parar (S)" onClick={onStop} disabled={!audioReady}>
          <Icon>
            <rect x="6.5" y="6.5" width="11" height="11" rx="1" />
          </Icon>
        </IconButton>
        <IconButton label="Fim" title="Fim (End)" onClick={onSeekEnd} disabled={!audioReady}>
          <Icon>
            <path d="M15.8 5H18v14h-2.2V5zM5 5.8v12.4L14.6 12 5 5.8z" />
          </Icon>
        </IconButton>
        <IconButton
          label={loop ? "Desligar loop" : "Ligar loop"}
          title="Loop (L)"
          onClick={onToggleLoop}
          pressed={loop}
        >
          <Icon>
            <path d="M7.2 7.2A6.2 6.2 0 0 1 18 9.4h-2.1A4.2 4.2 0 0 0 8.6 8.5L10 9.9 6.2 12 4.8 7.4l1.5.7A6.1 6.1 0 0 1 7.2 7.2zm9.6 9.6A6.2 6.2 0 0 1 6 14.6h2.1a4.2 4.2 0 0 0 7.3.9L14 14.1 17.8 12l1.4 4.6-1.5-.7a6.1 6.1 0 0 1-1 1z" />
          </Icon>
        </IconButton>
      </div>
      <div style={groupStyle} role="group" aria-label="Zoom e seleção">
        <IconButton label="Zoom +" title="Zoom + (+)" onClick={onZoomIn}>
          <Icon>
            <path d="M10.2 4.5a5.7 5.7 0 1 1 0 11.4 5.7 5.7 0 0 1 0-11.4zm0 2a3.7 3.7 0 1 0 0 7.4 3.7 3.7 0 0 0 0-7.4z" />
            <path d="M9.4 8.2h1.6v1.6H12.6v1.6H11v1.6H9.4v-1.6H7.8V9.8h1.6V8.2z" />
            <path d="m15.1 14.2 4.4 4.4-1.4 1.4-4.4-4.4 1.4-1.4z" />
          </Icon>
        </IconButton>
        <IconButton label="Zoom −" title="Zoom − (−)" onClick={onZoomOut}>
          <Icon>
            <path d="M10.2 4.5a5.7 5.7 0 1 1 0 11.4 5.7 5.7 0 0 1 0-11.4zm0 2a3.7 3.7 0 1 0 0 7.4 3.7 3.7 0 0 0 0-7.4z" />
            <path d="M7.8 9.8h4.8v1.6H7.8V9.8z" />
            <path d="m15.1 14.2 4.4 4.4-1.4 1.4-4.4-4.4 1.4-1.4z" />
          </Icon>
        </IconButton>
        <IconButton label="Visão geral" title="Visão geral (0)" onClick={onOverview}>
          <Icon>
            <path d="M4 9V4h5v2H6v3H4zm11-5h5v5h-2V6h-3V4zM4 15h2v3h3v2H4v-5zm14 3v-3h2v5h-5v-2h3z" />
          </Icon>
        </IconButton>
        <IconButton
          label="Enquadrar seleção"
          title="Enquadrar seleção (Z)"
          onClick={onZoomSelection}
          disabled={!hasSelection}
        >
          <Icon>
            <path d="M4 8V4h4v2H6v2H4zm12-4h4v4h-2V6h-2V4zM4 16h2v2h2v2H4v-4zm14 2v-2h2v4h-4v-2h2z" />
            <rect x="8" y="8" width="8" height="8" rx="1" fill="none" stroke="currentColor" strokeWidth="1.8" />
          </Icon>
        </IconButton>
        <IconButton
          label="Limpar seleção"
          title="Limpar seleção (Esc)"
          onClick={onClearSelection}
          disabled={!hasSelection}
        >
          <Icon>
            <path d="M5 5h6v2H7v4H5V5zm8 0h6v6h-2V7h-4V5zM5 13h2v4h4v2H5v-6zm12 4h-4v2h6v-6h-2v4z" />
            <path d="m8.2 8.2 7.6 7.6-1.4 1.4-7.6-7.6 1.4-1.4z" />
          </Icon>
        </IconButton>
        <IconButton
          label={waveMain ? "Espectrograma principal" : "Oscilograma principal"}
          title="Trocar oscilograma/espectrograma (V)"
          onClick={onToggleLayout}
          pressed={waveMain}
        >
          {waveMain ? (
            <Icon>
              <rect x="4" y="4" width="16" height="6" rx="1" opacity="0.45" />
              <path d="M4 13.5c2.2-3 3.4 3 5.2 0s3.2 3 5.2 0 3.2 3 5.6 0V20H4v-6.5z" />
            </Icon>
          ) : (
            <Icon>
              <path d="M4 5.5c2.2-2 3.4 2 5.2 0s3.2 2 5.2 0 3.2 2 5.6 0V9H4V5.5z" opacity="0.45" />
              <rect x="4" y="11" width="16" height="9" rx="1" />
            </Icon>
          )}
        </IconButton>
      </div>
    </>
  );
}
