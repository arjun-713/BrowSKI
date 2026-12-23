import { isPlainRecord, type TaskResult } from "./protocol";

export type Receipt = { result: TaskResult; task: string };

export const MAX_RECEIPTS = 12;
const STORAGE_KEY = "recentReceipts";

export function receiptKey(receipt: Receipt): string {
  return receipt.result.runId ?? receipt.result.finishedAt;
}

export function addReceipts(current: Receipt[], added: Receipt[]): Receipt[] {
  const known = new Set(current.map(receiptKey));
  const fresh = added.filter((receipt) => !known.has(receiptKey(receipt)));
  if (!fresh.length) return current;
  return [...current, ...fresh]
    .sort((a, b) => Date.parse(b.result.finishedAt) - Date.parse(a.result.finishedAt))
    .slice(0, MAX_RECEIPTS);
}

function isReceipt(value: unknown): value is Receipt {
  return (
    isPlainRecord(value) &&
    typeof value.task === "string" &&
    isPlainRecord(value.result) &&
    typeof value.result.finishedAt === "string" &&
    typeof value.result.summary === "string"
  );
}

/** Session storage lives in memory: answers are never written to disk by the panel. */
function sessionArea(): chrome.storage.StorageArea | undefined {
  return globalThis.chrome?.storage?.session;
}

export async function loadReceipts(): Promise<Receipt[]> {
  try {
    const stored = (await sessionArea()?.get(STORAGE_KEY))?.[STORAGE_KEY];
    return Array.isArray(stored) ? stored.filter(isReceipt).slice(0, MAX_RECEIPTS) : [];
  } catch {
    return [];
  }
}

export async function saveReceipts(receipts: Receipt[]): Promise<void> {
  try {
    await sessionArea()?.set({ [STORAGE_KEY]: receipts });
  } catch {
    // The list still works for this panel; only reopening would lose it.
  }
}
