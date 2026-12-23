import { useState } from "react";
import type { TaskResult } from "../src/protocol";
import { AnswerText } from "./AnswerText";
import { Icon } from "./Icon";
import { formatDuration, formatTokens } from "./display";

const OUTCOME_LABELS: Partial<Record<TaskResult["outcome"], string>> = {
  partially_completed: "Partially completed",
  blocked: "Blocked",
  failed: "Task failed",
  stopped: "Stopped",
  cancelled: "Stopped",
};

function plural(count: number, noun: string): string {
  return `${count} ${noun}${count === 1 ? "" : "s"}`;
}

function statLine(stats: NonNullable<TaskResult["stats"]>): string {
  return [
    plural(stats.steps, "step"),
    plural(stats.actions, "action"),
    plural(stats.modelCalls, "model call"),
    ...(stats.localDecisions ? [`${stats.localDecisions} by Laya`] : []),
    ...(stats.tokens ? [formatTokens(stats.tokens)] : []),
    formatDuration(stats.durationMs),
  ].join(" · ");
}

export function ResultCard({
  result,
  onRunAgain,
  disabled = false,
}: {
  result: TaskResult;
  onRunAgain: () => void;
  disabled?: boolean;
}) {
  const [copyState, setCopyState] = useState<"idle" | "copied" | "error">("idle");
  const verified = result.verdict?.verified ?? result.outcome === "verified_success";
  const answer = result.answer?.trim() || result.summary;
  const reason =
    result.verdict?.reason ||
    (verified ? "The runtime verified the requested outcome." : result.summary);
  const outcome = OUTCOME_LABELS[result.outcome];

  async function copyAnswer(): Promise<void> {
    try {
      await navigator.clipboard.writeText(answer);
      setCopyState("copied");
    } catch {
      setCopyState("error");
    }
  }

  return (
    <section className="result-card" aria-label="Task result">
      <div className="tear" aria-hidden="true" />
      <AnswerText text={answer} />
      <div className={`verdict ${verified ? "verdict-verified" : "verdict-unverified"}`}>
        <span className="stamp">
          <Icon name={verified ? "checkCircle" : "info"} size={15} />
          <strong>{verified ? "Verified" : "Not verified"}</strong>
        </span>
        {outcome && <span className="verdict-outcome">{outcome}</span>}
      </div>
      {reason !== answer && <p className="verdict-reason">{reason}</p>}
      <div className="receipt-footer">
        {result.stats && (
          <p className="result-stats" aria-label="Run statistics">
            {statLine(result.stats)}
          </p>
        )}
        <div className="result-actions">
          <button className="text-button" onClick={() => void copyAnswer()}>
            <Icon name={copyState === "copied" ? "check" : "copy"} size={14} />
            {copyState === "copied" ? "Copied" : "Copy answer"}
          </button>
          <button className="text-button" disabled={disabled} onClick={onRunAgain}>
            <Icon name="refresh" size={14} />
            Run again
          </button>
        </div>
      </div>
      {copyState === "error" && (
        <p className="inline-error" role="alert">
          Couldn’t copy. Select the answer text and copy it manually.
        </p>
      )}
    </section>
  );
}
