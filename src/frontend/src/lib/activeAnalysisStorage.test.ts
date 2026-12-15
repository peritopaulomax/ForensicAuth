import { beforeEach, describe, expect, it } from "vitest";
import {
  clearActiveAnalysis,
  clearDetachedQueue,
  enqueueDetached,
  MAX_DETACHED_JOBS,
  matchesResumeTarget,
  parametersKey,
  readActiveAnalysis,
  readDetachedQueue,
  removeDetached,
  updateDetached,
  writeActiveAnalysis,
  writeDetachedAnalysis,
} from "@/lib/activeAnalysisStorage";

function sample(jobId: string, evidenceId = "ev"): Parameters<typeof writeActiveAnalysis>[0] {
  return {
    jobId,
    pathname: "/cases/c1/analysis/image-group/jpeg",
    technique: "jpeg_ghosts",
    evidenceId,
    parametersKey: "{}",
    phase: "running",
    saved: false,
    search: "?tab=jpeg_ghosts",
    parameters: {},
    detached: false,
  };
}

describe("activeAnalysisStorage", () => {
  beforeEach(() => {
    sessionStorage.clear();
  });

  it("retoma somente a mesma tela, técnica, evidência e parâmetros", () => {
    const record = {
      jobId: "job-1",
      pathname: "/cases/c1/analysis/ela",
      technique: "ela",
      evidenceId: "ev-1",
      parametersKey: parametersKey({ quality: 90 }),
      phase: "running" as const,
      saved: false,
      search: "?tab=ela",
      parameters: { quality: 90 },
      detached: false,
    };
    writeActiveAnalysis(record);

    expect(readActiveAnalysis()?.jobId).toBe("job-1");
    expect(
      matchesResumeTarget(record, record.pathname, "ela", "ev-1", { quality: 90 }),
    ).toBe(true);
    expect(
      matchesResumeTarget(record, record.pathname, "ela", "ev-2", { quality: 90 }),
    ).toBe(false);
    expect(
      matchesResumeTarget({ ...record, saved: true }, record.pathname, "ela", "ev-1", { quality: 90 }),
    ).toBe(false);
  });

  it("limpa o registro da sessão", () => {
    writeActiveAnalysis(sample("job-2"));
    clearActiveAnalysis();
    expect(readActiveAnalysis()).toBeNull();
  });

  it("enfileira vários jobs deixados de lado sem apagar o anterior", () => {
    expect(enqueueDetached(sample("job-old", "ev-old")).ok).toBe(true);
    expect(enqueueDetached(sample("job-new", "ev-new")).ok).toBe(true);
    writeActiveAnalysis(sample("job-active", "ev-active"));

    const queue = readDetachedQueue();
    expect(queue.map((item) => item.jobId)).toEqual(["job-old", "job-new"]);
    expect(queue.every((item) => item.detached)).toBe(true);
    expect(readActiveAnalysis()?.jobId).toBe("job-active");

    expect(removeDetached("job-old")?.jobId).toBe("job-old");
    expect(readDetachedQueue().map((item) => item.jobId)).toEqual(["job-new"]);
  });

  it("respeita o limite da fila e marca conclusão na fila", () => {
    for (let i = 0; i < MAX_DETACHED_JOBS; i++) {
      expect(enqueueDetached(sample(`job-${i}`, `ev-${i}`)).ok).toBe(true);
    }
    const overflow = enqueueDetached(sample("job-overflow"));
    expect(overflow.ok).toBe(false);
    if (!overflow.ok) expect(overflow.reason).toBe("full");

    updateDetached("job-0", { phase: "completed", outcome: "completed" });
    expect(readDetachedQueue()[0]?.phase).toBe("completed");
    expect(readDetachedQueue()[0]?.outcome).toBe("completed");

    clearDetachedQueue();
    expect(readDetachedQueue()).toEqual([]);
  });

  it("migra o registro legado único para a fila", () => {
    writeDetachedAnalysis(sample("job-legacy"));
    expect(readDetachedQueue().map((item) => item.jobId)).toEqual(["job-legacy"]);
  });
});
