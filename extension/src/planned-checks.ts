import { isPlainRecord, type ExtensionSnapshot, type TaskResult } from "./protocol";

/** One check the agent planned for later, as the local runtime reports it. */
export type PlannedCheck = {
  checkId: string;
  label: string;
  dueAt: string;
  number: number;
  total: number;
  state: "planned" | "waiting" | "running";
  everyMinutes?: number;
  until?: string;
};

/** What a finished or waiting check says on the page the user is looking at. */
export type CheckNotice = {
  kind: "result" | "approval";
  title: string;
  label: string;
  text: string;
  note?: string;
};

export const CHECK_NOTICE_CHANNEL = "browski.check-notice";
export const MAX_PLANNED_CHECKS = 10;
const MAX_NOTICE_CHARS = 320;
const MENTION_DELAY_AFTER_MINUTES = 3;

export function isPlannedChecks(value: unknown): value is PlannedCheck[] {
  return (
    Array.isArray(value) &&
    // A running check is listed besides the planned ones.
    value.length <= MAX_PLANNED_CHECKS + 1 &&
    value.every(
      (check) =>
        isPlainRecord(check) &&
        isText(check.checkId, 64) &&
        isText(check.label, 160) &&
        typeof check.dueAt === "string" &&
        Number.isFinite(Date.parse(check.dueAt)) &&
        isPositive(check.number) &&
        isPositive(check.total) &&
        ["planned", "waiting", "running"].includes(String(check.state)) &&
        (check.everyMinutes === undefined || isPositive(check.everyMinutes)) &&
        (check.until === undefined || isText(check.until, 300)),
    )
  );
}

export function isCheckOutcome(value: unknown): value is NonNullable<TaskResult["check"]> {
  return (
    isPlainRecord(value) &&
    isText(value.checkId, 64) &&
    isText(value.label, 160) &&
    isPositive(value.number) &&
    isPositive(value.total) &&
    typeof value.last === "boolean" &&
    typeof value.announce === "boolean" &&
    Number.isSafeInteger(value.lateMinutes) &&
    (value.tabId === undefined || Number.isSafeInteger(value.tabId))
  );
}

/** Null when the user needs no update: a quiet repeat, or a check they stopped. */
export function resultNotice(result: TaskResult): CheckNotice | null {
  const check = result.check;
  if (!check?.announce || ["stopped", "cancelled"].includes(result.outcome)) return null;
  const answered = Boolean(result.answer?.trim());
  const verified = result.outcome === "verified_success";
  const ordinal = check.total > 1 ? ` ${check.number} of ${check.total}` : "";
  const late = check.lateMinutes >= MENTION_DELAY_AFTER_MINUTES;
  return {
    kind: "result",
    title: answered
      ? `Check${ordinal} ${verified ? "finished" : "finished, not verified"}`
      : `Check${ordinal} did not finish`,
    label: check.label,
    text: noticeText(result.answer?.trim() || result.verdict?.reason || result.summary),
    ...(late
      ? { note: `Ran ${formatMinutes(check.lateMinutes)} late, once Chrome was available.` }
      : {}),
  };
}

export function approvalNotice(
  snapshot: Pick<ExtensionSnapshot, "checks" | "pendingApproval">,
): CheckNotice | null {
  const running = snapshot.checks?.find((check) => check.state === "running");
  if (!running || !snapshot.pendingApproval) return null;
  const action = snapshot.pendingApproval.details?.action;
  return {
    kind: "approval",
    title: "A check needs your approval",
    label: running.label,
    text: noticeText(
      typeof action === "string" && action
        ? `${action}?`
        : snapshot.pendingApproval.summary,
    ),
  };
}

export function isCheckNotice(value: unknown): value is CheckNotice {
  return (
    isPlainRecord(value) &&
    ["result", "approval"].includes(String(value.kind)) &&
    isText(value.title, 80) &&
    isText(value.label, 160) &&
    typeof value.text === "string" &&
    value.text.length <= MAX_NOTICE_CHARS + 1 &&
    (value.note === undefined || isText(value.note, 160))
  );
}

export function describeRepeat(check: PlannedCheck): string | null {
  if (check.total <= 1 || !check.everyMinutes) return null;
  return `Every ${formatMinutes(check.everyMinutes)}, ${check.number} of ${check.total}`;
}

/** Time left, coarse enough that the panel only needs to update every few seconds. */
export function formatCountdown(dueAt: string, now: number): string {
  const seconds = Math.max(0, Math.round((Date.parse(dueAt) - now) / 1000));
  if (seconds < 60) return "in under 1 min";
  return `in ${formatMinutes(Math.round(seconds / 60))}`;
}

function formatMinutes(minutes: number): string {
  if (minutes < 60) return `${minutes} min`;
  if (minutes < 48 * 60) {
    const rest = minutes % 60;
    return rest ? `${Math.floor(minutes / 60)} h ${rest} min` : `${minutes / 60} h`;
  }
  return `${Math.round(minutes / (24 * 60))} days`;
}

/** Answers are Markdown; a notification shows plain words. */
function noticeText(markdown: string): string {
  const plain = markdown
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/^\s*(?:#{1,6}|[-*+])\s+/gm, "")
    .replace(/(?<!\w)(\*{1,3}|`)(\S(?:.*?\S)?)\1/g, "$2")
    .replace(/\s+/g, " ")
    .trim();
  if (plain.length <= MAX_NOTICE_CHARS) return plain;
  const cut = plain.slice(0, MAX_NOTICE_CHARS);
  return `${cut.slice(0, Math.max(cut.lastIndexOf(" "), MAX_NOTICE_CHARS - 40))}…`;
}

function isText(value: unknown, maximum: number): value is string {
  return typeof value === "string" && value.length > 0 && value.length <= maximum;
}

function isPositive(value: unknown): value is number {
  return Number.isSafeInteger(value) && Number(value) >= 1;
}
