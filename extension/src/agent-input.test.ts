import { afterEach, describe, expect, it, vi } from "vitest";
import { AGENT_INPUT_CHANNEL, AgentInput, inputCue, isInputCue } from "./agent-input";

const BOX = { x: 1, y: 1, width: 10, height: 10 };
const key = (params: Record<string, unknown>) => inputCue("Input.dispatchKeyEvent", params);

describe("input cues", () => {
  it("shows mouse moves and presses, not releases", () => {
    const mouse = (type: string) =>
      inputCue("Input.dispatchMouseEvent", { type, x: 10, y: 20 });
    expect(mouse("mouseMoved")).toEqual({ kind: "point", x: 10, y: 20, press: false });
    expect(mouse("mousePressed")).toEqual({ kind: "point", x: 10, y: 20, press: true });
    expect(mouse("mouseReleased")).toBeNull();
  });

  it("shows typed characters once and named keys with their modifiers", () => {
    expect(key({ type: "keyDown", key: "a" })).toBeNull();
    expect(key({ type: "keyDown", key: "A", modifiers: 8 })).toBeNull();
    expect(key({ type: "char", text: "a" })).toEqual({ kind: "text", text: "a" });
    expect(key({ type: "char", text: "\r" })).toBeNull();
    expect(key({ type: "keyDown", key: "Enter" })).toEqual({
      kind: "key",
      keys: ["Enter"],
    });
    expect(key({ type: "keyDown", key: "a", modifiers: 4 })).toEqual({
      kind: "key",
      keys: ["Cmd", "A"],
    });
    expect(key({ type: "keyDown", key: "Control", modifiers: 2 })).toBeNull();
    expect(key({ type: "keyUp", key: "Enter" })).toBeNull();
  });

  it("knows the scroll direction of both scroll commands", () => {
    expect(
      inputCue("Input.dispatchMouseEvent", { type: "mouseWheel", x: 1, y: 1, deltaY: 300 }),
    ).toEqual({ kind: "scroll", direction: "down" });
    expect(
      inputCue("Input.synthesizeScrollGesture", { x: 1, y: 1, yDistance: -300 }),
    ).toEqual({ kind: "scroll", direction: "down" });
  });

  it("ignores every other command and malformed cues", () => {
    expect(inputCue("Runtime.evaluate", { expression: "1" })).toBeNull();
    expect(
      inputCue("Input.dispatchMouseEvent", { type: "mouseMoved", x: "1", y: 2 }),
    ).toBeNull();
    expect(isInputCue({ kind: "point", x: 1, y: Number.NaN, press: true })).toBe(false);
    expect(isInputCue({ kind: "scroll", direction: "left" })).toBe(false);
    expect(isInputCue({ kind: "target", box: { ...BOX, width: 0 }, press: true })).toBe(
      false,
    );
    expect(isInputCue({ kind: "target", box: BOX, press: true })).toBe(true);
    expect(isInputCue({ kind: "key", keys: ["Tab"] })).toBe(true);
  });
});

describe("AgentInput", () => {
  afterEach(() => vi.useRealTimers());

  it("remembers the cursor per tab until the tab is released", async () => {
    const send = vi.fn(async () => true);
    const input = new AgentInput(send);
    const box = { x: 5, y: 6, width: 100, height: 20 };
    await input.target(7, box, true);
    expect(send).toHaveBeenCalledWith(7, {
      type: AGENT_INPUT_CHANNEL,
      cue: { kind: "target", box, press: true },
    });
    expect(input.pointer(7)).toEqual({ x: 55, y: 16 });
    input.forget(7);
    expect(input.pointer(7)).toBeUndefined();
  });

  it("leaves out positions inside embedded sites but shows typing there", () => {
    const send = vi.fn(async () => true);
    const input = new AgentInput(send);
    input.observe(7, true, "Input.dispatchMouseEvent", {
      type: "mousePressed",
      x: 1,
      y: 2,
    });
    expect(send).not.toHaveBeenCalled();
    input.observe(7, true, "Input.insertText", { text: "hi" });
    expect(send).toHaveBeenCalledOnce();
  });

  it("never holds up the agent when the page does not answer or has no cursor", async () => {
    vi.useFakeTimers();
    const silent = new AgentInput(() => new Promise(() => undefined));
    const waiting = silent.target(7, BOX, false);
    await vi.advanceTimersByTimeAsync(450);
    await expect(waiting).resolves.toBeUndefined();
    const absent = new AgentInput(() => Promise.reject(new Error("no receiver")));
    await expect(absent.target(7, BOX, false)).resolves.toBeUndefined();
  });
});
