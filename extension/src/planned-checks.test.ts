import { describe, expect, it } from "vitest";
import {
  formatCountdown,
  isCheckNotice,
  isPlannedChecks,
  resultNotice,
} from "./planned-checks";
import type { TaskResult } from "./protocol";

const result: TaskResult = {
  sessionId: "s",
  outcome: "verified_success",
  summary: "summary",
  answer: "## Status\n- The **timer** shows [03:12](https://example.test/)",
  finishedAt: "2026-12-23T10:00:00Z",
  check: {
    checkId: "c",
    label: "Read the timer",
    number: 2,
    total: 5,
    last: false,
    announce: true,
    lateMinutes: 72,
  },
};

describe("check notices", () => {
  it("states the finding in plain words and admits a delay", () => {
    const notice = resultNotice(result);
    expect(notice).toEqual({
      kind: "result",
      title: "Check 2 of 5 finished",
      label: "Read the timer",
      text: "Status The timer shows 03:12",
      note: "Ran 1 h 12 min late, once Chrome was available.",
    });
    expect(isCheckNotice(notice)).toBe(true);
  });

  it("never presents an unverified or missing answer as finished", () => {
    expect(resultNotice({ ...result, outcome: "partially_completed" })?.title).toBe(
      "Check 2 of 5 finished, not verified",
    );
    const blocked = { ...result, outcome: "blocked" as const, answer: undefined };
    expect(resultNotice(blocked)).toMatchObject({
      title: "Check 2 of 5 did not finish",
      text: "summary",
    });
    expect(resultNotice({ ...result, outcome: "cancelled" })).toBeNull();
    expect(resultNotice({ ...result, check: undefined })).toBeNull();
  });

  it("cuts long answers to what a slip can hold", () => {
    const notice = resultNotice({ ...result, answer: "word ".repeat(400) });
    expect(notice?.text.length).toBeLessThanOrEqual(321);
    expect(notice?.text.endsWith("word…")).toBe(true);
    expect(isCheckNotice(notice)).toBe(true);
  });
});

describe("planned check list", () => {
  it("validates what the runtime sends", () => {
    const check = {
      checkId: "c",
      label: "Read the timer",
      dueAt: "2026-12-23T10:00:00Z",
      number: 1,
      total: 1,
      state: "planned",
    };
    expect(isPlannedChecks([check])).toBe(true);
    expect(isPlannedChecks([{ ...check, dueAt: "soon" }])).toBe(false);
    expect(isPlannedChecks([{ ...check, state: "done" }])).toBe(false);
    expect(isPlannedChecks(Array.from({ length: 12 }, () => check))).toBe(false);
  });

  it("counts down in readable steps", () => {
    const now = Date.parse("2026-12-23T10:00:00Z");
    expect(formatCountdown("2026-12-23T10:00:20Z", now)).toBe("in under 1 min");
    expect(formatCountdown("2026-12-23T10:10:00Z", now)).toBe("in 10 min");
    expect(formatCountdown("2026-12-23T12:30:00Z", now)).toBe("in 2 h 30 min");
    expect(formatCountdown("2026-12-27T10:00:00Z", now)).toBe("in 4 days");
  });
});
