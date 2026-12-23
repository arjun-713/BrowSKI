import { useEffect, useState } from "react";
import { describeRepeat, formatCountdown, type PlannedCheck } from "../src/planned-checks";
import { Icon } from "./Icon";

/** Checks the agent will run later, with the time left and a way to call them off. */
export function PlannedChecks({
  checks,
  disabled,
  onCancel,
}: {
  checks: PlannedCheck[];
  disabled: boolean;
  onCancel: (checkId: string) => void;
}) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 5_000);
    return () => window.clearInterval(timer);
  }, []);
  // The check in progress is already printed on the tape below.
  const planned = checks.filter((check) => check.state !== "running");
  if (planned.length === 0) return null;

  return (
    <section className="planned-checks" aria-labelledby="planned-heading">
      <h2 id="planned-heading">Later</h2>
      <ul>
        {planned.map((check) => {
          const repeat = describeRepeat(check);
          return (
            <li key={check.checkId}>
              <time dateTime={check.dueAt}>{formatDue(check.dueAt, now)}</time>
              <div>
                <p className="planned-label" title={check.label}>
                  {check.label}
                </p>
                <p className="planned-meta">
                  {check.state === "waiting"
                    ? "Starts when the current task ends"
                    : formatCountdown(check.dueAt, now)}
                  {repeat && ` · ${repeat}`}
                </p>
              </div>
              <button
                type="button"
                className="icon-button"
                disabled={disabled}
                title="Cancel this check"
                aria-label={`Cancel check: ${check.label}`}
                onClick={() => onCancel(check.checkId)}
              >
                <Icon name="close" size={14} />
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function formatDue(dueAt: string, now: number): string {
  const due = new Date(dueAt);
  const time = due.toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
  if (due.toDateString() === new Date(now).toDateString()) return time;
  return `${due.toLocaleDateString([], { day: "numeric", month: "short" })} ${time}`;
}
