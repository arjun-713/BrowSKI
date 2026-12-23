import { isPlainRecord } from "./protocol";

/**
 * Shows the agent's own mouse and keyboard in the page it works in. This is decoration:
 * cues are derived from commands that run anyway and never delay or change them. Only
 * `target`, which the runtime asks for before it looks up a target, waits for the glide.
 */

export const AGENT_INPUT_CHANNEL = "browski.agent-input";
/** Sent by the runtime before it acts on an element; never forwarded to the page. */
export const SHOW_POINTER = "Browski.showPointer";
const MAX_GLIDE_WAIT_MS = 450;

export type Point = { x: number; y: number };
export type Box = Point & { width: number; height: number };

export type InputCue =
  /** An element the runtime is about to use. */
  | { kind: "target"; box: Box; press: boolean }
  | { kind: "point"; x: number; y: number; press: boolean }
  | { kind: "text"; text: string }
  | { kind: "key"; keys: string[] }
  | { kind: "scroll"; direction: "up" | "down" };

export type AgentInputMessage = { type: typeof AGENT_INPUT_CHANNEL; cue: InputCue };

type Params = Record<string, unknown>;

const KEY_NAMES: Record<string, string> = {
  ArrowDown: "Down",
  ArrowLeft: "Left",
  ArrowRight: "Right",
  ArrowUp: "Up",
  Escape: "Esc",
  PageDown: "Page down",
  PageUp: "Page up",
  " ": "Space",
};
const MODIFIERS = [
  [2, "Ctrl"],
  [1, "Option"],
  [8, "Shift"],
  [4, "Cmd"],
] as const;

export function pointOf(params: Params): Point | null {
  const { x, y } = params;
  return typeof x === "number" && typeof y === "number" && Number.isFinite(x + y)
    ? { x, y }
    : null;
}

export function boxOf(value: unknown): Box | null {
  if (!isPlainRecord(value)) return null;
  const { width, height } = value;
  const point = pointOf(value);
  return point &&
    typeof width === "number" &&
    typeof height === "number" &&
    width > 0 &&
    height > 0 &&
    Number.isFinite(width + height)
    ? { ...point, width, height }
    : null;
}

function keyCue(params: Params): InputCue | null {
  const key = typeof params.key === "string" ? params.key : "";
  const pressed = typeof params.modifiers === "number" ? params.modifiers : 0;
  // Ordinary characters arrive as text; Shift alone only makes a capital letter.
  if (!key || (key.length === 1 && (pressed & ~8) === 0)) return null;
  if (MODIFIERS.some(([, name]) => key === name) || /^(Control|Alt|Meta)$/.test(key)) {
    return null;
  }
  const held = MODIFIERS.filter(([bit]) => pressed & bit).map(([, name]) => name);
  const name = KEY_NAMES[key] ?? (key.length === 1 ? key.toUpperCase() : key);
  return { kind: "key", keys: [...held, name.slice(0, 20)] };
}

/** What a browser command looks like as mouse or keyboard use, if it is any. */
export function inputCue(method: string, params: Params): InputCue | null {
  const point = pointOf(params);
  switch (method) {
    case "Input.dispatchMouseEvent":
      if (params.type === "mouseWheel") {
        return typeof params.deltaY === "number" && params.deltaY !== 0
          ? { kind: "scroll", direction: params.deltaY > 0 ? "down" : "up" }
          : null;
      }
      return point && (params.type === "mouseMoved" || params.type === "mousePressed")
        ? { kind: "point", ...point, press: params.type === "mousePressed" }
        : null;
    case "Input.synthesizeScrollGesture":
      // Opposite sign to the wheel: a finger moving up scrolls the page down.
      return typeof params.yDistance === "number" && params.yDistance !== 0
        ? { kind: "scroll", direction: params.yDistance < 0 ? "down" : "up" }
        : null;
    case "Input.dispatchKeyEvent":
      if (params.type === "char") {
        const text = typeof params.text === "string" ? params.text : "";
        return text >= " " ? { kind: "text", text } : null;
      }
      return params.type === "keyDown" || params.type === "rawKeyDown"
        ? keyCue(params)
        : null;
    case "Input.insertText":
      return typeof params.text === "string" && params.text
        ? { kind: "text", text: params.text }
        : null;
    default:
      return null;
  }
}

export function isInputCue(value: unknown): value is InputCue {
  if (!isPlainRecord(value)) return false;
  switch (value.kind) {
    case "target":
      return boxOf(value.box) !== null && typeof value.press === "boolean";
    case "point":
      return pointOf(value) !== null && typeof value.press === "boolean";
    case "text":
      return typeof value.text === "string";
    case "key":
      return (
        Array.isArray(value.keys) && value.keys.every((key) => typeof key === "string")
      );
    case "scroll":
      return value.direction === "up" || value.direction === "down";
    default:
      return false;
  }
}

export class AgentInput {
  /** Where the cursor rests, so it is still there after the page changes. */
  private readonly pointers = new Map<number, Point>();

  constructor(
    private readonly send: (tabId: number, message: AgentInputMessage) => Promise<unknown>,
  ) {}

  pointer(tabId: number): Point | undefined {
    return this.pointers.get(tabId);
  }

  forget(tabId: number): void {
    this.pointers.delete(tabId);
  }

  /** Show a command while it runs. Coordinates of embedded sites are not page positions. */
  observe(tabId: number, embedded: boolean, method: string, params: Params): void {
    const cue = inputCue(method, params);
    if (cue && !(embedded && cue.kind === "point")) void this.play(tabId, cue);
  }

  /** Move the cursor to a target before the runtime acts on it. */
  async target(tabId: number, box: Box, press: boolean): Promise<void> {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const limit = new Promise<void>((resolve) => {
      timer = setTimeout(resolve, MAX_GLIDE_WAIT_MS);
    });
    await Promise.race([this.play(tabId, { kind: "target", box, press }), limit]);
    clearTimeout(timer);
  }

  private async play(tabId: number, cue: InputCue): Promise<void> {
    if (cue.kind === "point") this.pointers.set(tabId, { x: cue.x, y: cue.y });
    if (cue.kind === "target") {
      const { x, y, width, height } = cue.box;
      this.pointers.set(tabId, { x: x + width / 2, y: y + height / 2 });
    }
    try {
      await this.send(tabId, { type: AGENT_INPUT_CHANNEL, cue });
    } catch {
      // Protected pages and tabs open before installation have no cursor.
    }
  }
}
