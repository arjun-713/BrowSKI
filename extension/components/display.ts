import type { TimelineEvent } from "../src/protocol";

const MAX_PATH_LENGTH = 26;

function parsePage(url?: string): URL | null {
  if (!url) return null;
  try {
    const parsed = new URL(url);
    return ["https:", "http:"].includes(parsed.protocol) ? parsed : null;
  } catch {
    return null;
  }
}

export function pageHost(url?: string): string {
  return parsePage(url)?.hostname ?? "";
}

/** The end of the path, which is what tells pages of one site apart. */
export function pagePath(url?: string): string {
  const parsed = parsePage(url);
  if (!parsed || parsed.pathname === "/") return "";
  let path = parsed.pathname;
  try {
    path = decodeURIComponent(path);
  } catch {
    // A malformed escape stays readable as it is.
  }
  return path.length > MAX_PATH_LENGTH ? `…${path.slice(1 - MAX_PATH_LENGTH)}` : path;
}

export function formatDuration(milliseconds: number): string {
  const seconds = Math.max(0, Math.round(milliseconds / 1000));
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ${seconds % 60}s`;
  return `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}

/** Time left, as a clock: 29:40, or 1:02:05 above an hour. */
export function formatCountdown(seconds: number): string {
  const pad = (value: number) => String(value).padStart(2, "0");
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  return hours > 0
    ? `${hours}:${pad(minutes)}:${pad(seconds % 60)}`
    : `${minutes}:${pad(seconds % 60)}`;
}

export function formatTokens(tokens: number): string {
  if (tokens < 1000) return `${tokens} tokens`;
  if (tokens < 1_000_000) return `${Math.round(tokens / 1000)}k tokens`;
  return `${(tokens / 1_000_000).toFixed(1)}M tokens`;
}

export type StepGroup = { event: TimelineEvent; count: number };

/** Fold neighbouring lines that say the same thing; the newest one stands for them. */
export function groupRepeatedSteps(events: TimelineEvent[]): StepGroup[] {
  const groups: StepGroup[] = [];
  for (const event of events) {
    const last = groups.at(-1);
    const repeats =
      last &&
      last.event.label === event.label &&
      last.event.status === event.status &&
      event.status !== "failed" &&
      !event.failure;
    if (repeats) groups[groups.length - 1] = { event, count: last.count + 1 };
    else groups.push({ event, count: 1 });
  }
  return groups;
}
