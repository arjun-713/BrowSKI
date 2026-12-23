import { useEffect, useState } from "react";
import type { TimelineEvent, RuntimeStatus } from "../src/protocol";
import { Icon, type IconName } from "./Icon";
import {
  formatDuration,
  groupRepeatedSteps,
  pageHost,
  pagePath,
  type StepGroup,
} from "./display";

const VISIBLE_STEPS = 6;
const ACTIVE: ReadonlySet<RuntimeStatus> = new Set([
  "running",
  "paused",
  "awaiting_approval",
]);

function statusTitle(status: RuntimeStatus | undefined, host: string): string {
  switch (status) {
    case "running":
      return host ? `Working on ${host}…` : "Working in your browser…";
    case "paused":
      return "Paused. Ready when you are.";
    case "awaiting_approval":
      return "Waiting for your approval";
    case "completed":
      return "Finished browsing";
    case "partially_completed":
      return "Finished with an incomplete outcome";
    case "failed":
      return "The task ran into a problem";
    case "blocked":
      return "The task needs your attention";
    case "stopped":
    case "cancelled":
      return "Task stopped";
    default:
      return "Activity";
  }
}

/** Re-render every second while work is live, so the elapsed time keeps moving. */
function useNow(ticking: boolean): number {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (!ticking) return;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [ticking]);
  return now;
}

export function ActionTimeline({
  events,
  status,
  busy = false,
  answered = false,
  onControl,
}: {
  events: TimelineEvent[];
  status?: RuntimeStatus;
  busy?: boolean;
  /** An answer is shown below and only its check is still running. */
  answered?: boolean;
  onControl?: (control: "pause" | "resume") => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const live = status === "running";
  const active = status !== undefined && ACTIVE.has(status);
  const now = useNow(active);
  const ordered = [...events].sort((a, b) => a.sequence - b.sequence);
  const total = ordered.at(-1)?.sequence ?? 0;
  const dropped = total - ordered.length;
  // Once there is an answer it leads; the log folds away until asked for.
  const printing = active && !answered;
  const recent = printing ? groupRepeatedSteps(ordered).slice(-VISIBLE_STEPS) : [];
  const visible = expanded ? ordered.map((event) => ({ event, count: 1 })) : recent;
  const host = pageHost([...ordered].reverse().find((event) => event.pageUrl)?.pageUrl);
  const elapsed = now - Date.parse(ordered.at(0)?.createdAt ?? "");

  const toggle = (
    <button
      className="steps-toggle text-button"
      aria-expanded={expanded}
      onClick={() => setExpanded(!expanded)}
    >
      {!expanded
        ? `Show all ${total} steps`
        : printing
          ? "Show recent steps"
          : "Hide steps"}
    </button>
  );

  return (
    <section className={`run-block ${live ? "is-live" : ""}`} aria-label="Agent activity">
      <div className="run-heading">
        <span className={`agent-avatar ${live ? "is-working" : ""}`}>
          <Icon name="brand" size={16} />
        </span>
        <p role="status">
          {answered && live ? "Checking the answer…" : statusTitle(status, host)}
        </p>
        {onControl && (status === "running" || status === "paused") && (
          <button
            className="icon-button"
            disabled={busy}
            aria-label={status === "paused" ? "Resume task" : "Pause task"}
            title={status === "paused" ? "Resume task" : "Pause task"}
            onClick={() => onControl(status === "paused" ? "resume" : "pause")}
          >
            <Icon name={status === "paused" ? "play" : "pause"} size={15} />
          </button>
        )}
        {!active && ordered.length > 0 && toggle}
      </div>
      {active && (answered || ordered.length > VISIBLE_STEPS) && toggle}
      {expanded && dropped > 0 && (
        <p className="run-starting">
          {dropped} earlier {dropped === 1 ? "step is" : "steps are"} no longer kept.
        </p>
      )}
      {visible.length > 0 && (
        <ol className="timeline-list" aria-label="Runtime activity">
          {visible.map((group, index) => (
            <TimelineRow
              key={group.event.eventId}
              group={group}
              live={live && index === visible.length - 1}
            />
          ))}
        </ol>
      )}
      {ordered.length === 0 && active && (
        <p className="run-starting">Feeding the first line…</p>
      )}
      {active && Number.isFinite(elapsed) && (
        <p className="run-meter" aria-label="Progress so far">
          {total} {total === 1 ? "line" : "lines"} · {formatDuration(elapsed)}
        </p>
      )}
    </section>
  );
}

const ACTION_ICONS: readonly (readonly [RegExp, IconName])[] = [
  [/^(search|looking up)/, "search"],
  [/^(typ|input|fill|enter|press)/, "type"],
  [/^(click|select)/, "click"],
  [/^scroll/, "scroll"],
  [/^switch/, "tab"],
  [/^(checking|trying|page changed|reobserv)/, "refresh"],
  [/^(wait|openai is unavailable|task paused)/, "wait"],
  [/^visiting/, "link"],
  [/^(comparing|compiling)/, "thought"],
  [/^prepared/, "file"],
  [/^(read|observ|extract)/, "read"],
  [/^(open|navigat|went back)/, "globe"],
];

function actionIcon(event: TimelineEvent): IconName {
  if (event.status === "failed") return "info";
  if (event.type === "DecisionMade" || event.type === "DecisionStarted") return "thought";
  if (event.type === "RunStarted" || event.type === "RunResumed") return "play";
  // Only the leading verb decides; the rest can quote any text from a page.
  const label = event.label.toLowerCase();
  const match = ACTION_ICONS.find(([verb]) => verb.test(label));
  if (match) return match[1];
  if (event.type?.includes("Verification") || event.type === "RunCompleted") return "check";
  return "globe";
}

function TimelineRow({ group, live }: { group: StepGroup; live: boolean }) {
  const { event, count } = group;
  const date = new Date(event.createdAt);
  const time = Number.isNaN(date.getTime())
    ? ""
    : date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const host = pageHost(event.pageUrl);
  // The label may already name the site; then the path is the useful part.
  const place = host && event.label.includes(host) ? pagePath(event.pageUrl) : host;
  return (
    <li
      className={`timeline-item event-${event.status} ${live ? "is-live" : ""}`}
      aria-current={live ? "step" : undefined}
    >
      <span className="step-number" aria-hidden="true">
        {String(event.sequence).padStart(2, "0")}
      </span>
      <span className="timeline-icon">
        <Icon name={actionIcon(event)} size={15} />
      </span>
      <div className="timeline-copy">
        {event.detail ? (
          <details className="step-detail">
            <summary>
              <span>{event.label}</span>
              <Icon name="chevron" size={12} />
            </summary>
            <p>{event.detail}</p>
          </details>
        ) : (
          <p className="step-label">{event.label}</p>
        )}
        <div className="timeline-meta">
          {count > 1 && <span aria-label={`Repeated ${count} times`}>×{count}</span>}
          {place && <span className="step-host">{place}</span>}
          <time dateTime={event.createdAt}>{time}</time>
          {event.status === "failed" && <span className="text-danger">Failed</span>}
          {event.status === "running" && <span>In progress</span>}
        </div>
        {event.failure && <p className="inline-error">{event.failure.safeMessage}</p>}
      </div>
    </li>
  );
}
