import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { uploadEvidence } from "@/services/evidence";

export default function Upload() {
  const [caseId, setCaseId] = useState("");
  const [groupLabel, setGroupLabel] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [result, setResult] = useState<string | null>(null);

  const mutation = useMutation({
    mutationFn: (vars: { caseId: string; file: File; groupLabel: string }) =>
      uploadEvidence(vars.caseId, vars.file, vars.groupLabel),
    onSuccess: (data) => {
      setResult(
        `Evidência ${data.id} enviada com sucesso!\nTipo: ${data.file_type}\nSHA-256: ${data.sha256}\nRótulo: ${data.group_label || groupLabel}`
      );
    },
    onError: (err: Error) => {
      setResult(`Erro: ${err.message}`);
    },
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setResult(null);
    if (!file || !caseId || !groupLabel.trim()) {
      setResult("Preencha todos os campos (incluindo o rótulo do grupo)");
      return;
    }
    mutation.mutate({ caseId, file, groupLabel: groupLabel.trim() });
  };

  return (
    <div className="upload-page">
      <h2>Upload de Evidência</h2>

      <form onSubmit={handleSubmit} className="card">
        <div className="form-group">
          <label htmlFor="caseId">ID do Caso</label>
          <input
            id="caseId"
            type="text"
            value={caseId}
            onChange={(e) => setCaseId(e.target.value)}
            required
            placeholder="ID do caso"
          />
        </div>

        <div className="form-group">
          <label htmlFor="groupLabel">Rótulo do grupo</label>
          <input
            id="groupLabel"
            type="text"
            value={groupLabel}
            onChange={(e) => setGroupLabel(e.target.value)}
            required
            placeholder="Ex.: Camera A"
          />
        </div>

        <div className="form-group">
          <label htmlFor="file">Arquivo</label>
          <input
            id="file"
            type="file"
            onChange={(e) => setFile(e.target.files?.[0] || null)}
            required
            accept="image/*,audio/*,video/*,application/pdf,.heic,.heif,.jp2,.ts,.mts,.m2ts,.mkv,.webm,.wmv,.flac,.amr,.awb,.wma,.zip,.docx,.xlsx,.pptx,.odt,.ods,.xml,.json"
          />
          {file && (
            <small>
              {file.name} — {(file.size / 1024 / 1024).toFixed(2)} MB
            </small>
          )}
        </div>

        <button type="submit" disabled={mutation.isPending}>
          {mutation.isPending ? "Enviando..." : "Enviar Evidência"}
        </button>
      </form>

      {result && (
        <div className="card result-card">
          <h3>Resultado</h3>
          <pre>{result}</pre>
        </div>
      )}
    </div>
  );
}
