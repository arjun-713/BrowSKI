import { afterEach, describe, expect, it, vi } from "vitest";
import type { TaskResult } from "./protocol";
import { addReceipts, loadReceipts, saveReceipts, type Receipt } from "./receipts";
import { toolbarBadge } from "./toolbar-badge";

function receipt(minute: number): Receipt {
  const result: TaskResult = {
    sessionId: "session",
    runId: `run-${minute}`,
    outcome: "verified_success",
    summary: "Done",
    finishedAt: new Date(Date.UTC(2026, 0, 1, 10, minute)).toISOString(),
  };
  return { task: `Task ${minute}`, result };
}

afterEach(() => vi.unstubAllGlobals());

describe("recent receipts", () => {
  it("keeps the newest twelve without duplicates", () => {
    const many = Array.from({ length: 15 }, (_, minute) => receipt(minute));
    const kept = addReceipts([], many);
    expect(kept).toHaveLength(12);
    expect(kept[0].task).toBe("Task 14");
    expect(addReceipts(kept, [receipt(14)])).toBe(kept);
  });

  it("survives reopening the panel and ignores damaged or missing storage", async () => {
    const memory: Record<string, unknown> = {};
    const session = {
      get: async (key: string) => ({ [key]: memory[key] }),
      set: async (values: object) => void Object.assign(memory, values),
    };
    vi.stubGlobal("chrome", { storage: { session } });
    await saveReceipts([receipt(1)]);
    expect(await loadReceipts()).toEqual([receipt(1)]);
    memory.recentReceipts = [{ task: 4 }, receipt(2)];
    expect(await loadReceipts()).toEqual([receipt(2)]);
    vi.stubGlobal("chrome", {});
    expect(await loadReceipts()).toEqual([]);
  });
});

describe("toolbar badge", () => {
  const { result } = receipt(1);
  const pendingApproval = {
    approvalId: "a",
    sessionId: "session",
    title: "Place order?",
    summary: "",
    risk: "high",
  } as const;

  it("asks for approval first, then reports an unseen result, then clears", () => {
    expect(toolbarBadge({ pendingApproval, lastResult: result }, true).text).toBe("!");
    expect(toolbarBadge({ pendingApproval: null, lastResult: result }, true)).toEqual({
      text: "1",
      title: "BROWSKI finished your task",
    });
    const failed = { ...result, outcome: "failed" } as const;
    expect(
      toolbarBadge({ pendingApproval: null, lastResult: failed }, true).title,
    ).toContain("stopped");
    expect(toolbarBadge({ pendingApproval: null, lastResult: result }, false).text).toBe(
      "",
    );
  });
});
