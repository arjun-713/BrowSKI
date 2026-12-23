import type { TimelineEvent } from "./protocol";

export const MAX_TIMELINE_EVENTS = 400;

/** Bound a long run's log, always keeping its first event for the start time. */
export function boundTimeline(events: TimelineEvent[]): TimelineEvent[] {
  if (events.length <= MAX_TIMELINE_EVENTS) return events;
  return [events[0], ...events.slice(1 - MAX_TIMELINE_EVENTS)];
}
