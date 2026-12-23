import type { Box, InputCue, Point } from "../../src/agent-input";

const TAG_REST_MS = 900;
const PRESSED_REST_MS = 900;
const TAG_CHARS = 26;
const TAG_ROOM = { x: 260, y: 64 };
/** Space between an element and its outline. */
const GAP = 4;

export const CURSOR_STYLE = `
  /* A popover, so the cursor stays above the page's own dialogs. */
  .agent {
    position: fixed;
    inset: 0;
    width: auto;
    height: auto;
    margin: 0;
    padding: 0;
    border: 0;
    overflow: visible;
    background: none;
    pointer-events: none;
  }
  .agent[data-hidden] { visibility: hidden; }
  .cursor-x, .cursor-y { position: absolute; top: 0; left: 0; width: 0; height: 0; }
  .arrow {
    position: absolute;
    top: -4.6px;
    left: -4.6px;
    width: 32px;
    height: 32px;
    overflow: visible;
    transform-origin: 4.6px 4.6px;
    filter:
      drop-shadow(0 1px 1px rgb(0 0 0 / 28%))
      drop-shadow(0 3px 5px rgb(0 0 0 / 22%));
  }
  /* The outline takes the shape of the element it marks. */
  .target {
    position: absolute;
    border: 2px solid #ff7a1a;
    box-sizing: border-box;
    box-shadow: 0 0 0 1px rgb(255 255 255 / 65%);
    opacity: 0;
    transition: opacity 180ms ease-out;
  }
  .target[data-shown] { opacity: 1; }
  .echo { position: absolute; inset: -2px; border-radius: inherit; }
  .tag {
    position: absolute;
    left: 0;
    display: flex;
    align-items: center;
    gap: 5px;
    height: 30px;
    padding: 0 10px;
    border-radius: 8px;
    box-sizing: border-box;
    color: #f6f1e7;
    background: #141210;
    box-shadow:
      0 0 0 1px rgb(255 255 255 / 12%),
      0 6px 16px -4px rgb(0 0 0 / 45%);
    font: 500 13px/1 ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif;
    white-space: pre;
    opacity: 0;
    transition: opacity 140ms ease-out;
  }
  .tag[data-shown] { opacity: 1; }
  .agent[data-flip-x] .tag { right: 0; left: auto; }
  .keyboard {
    flex: none;
    width: 20px;
    height: 14px;
    margin-right: 3px;
    fill: none;
    stroke: #ff9a4d;
    stroke-width: 1.5;
    stroke-linecap: round;
  }
  .tag[data-kind="scroll"] .keyboard, .tag[data-kind="key"] .keyboard { display: none; }
  .tag[data-kind="key"] { padding: 0 5px; }
  /* Drawn as generated content: it is not text of the page the agent reads. */
  .word::before { content: attr(data-word); }
  .tag[data-kind="key"] .word {
    min-width: 20px;
    padding: 4px 6px;
    border-radius: 4px;
    box-sizing: border-box;
    color: #1b0d03;
    background: #ff9a4d;
    font-size: 12px;
    font-weight: 600;
    text-align: center;
  }
  .tag[data-kind="text"] .word::after {
    content: "";
    display: inline-block;
    width: 1.5px;
    height: 13px;
    margin-left: 2px;
    background: #ff9a4d;
    vertical-align: -2px;
  }
  @media (prefers-reduced-motion: reduce) { .tag, .target { transition: none; } }
`;

const ARROW = `<svg class="arrow" viewBox="-4 -4 28 28" aria-hidden="true">
  <path d="M.35 2.37A1.1 1.1 0 0 1 2.02 1.28L14.25 9.01A1.59 1.59 0 0 1 13.59 11.93L8.9
    12.48A1.5 1.5 0 0 0 7.79 13.21L5.37 17.26A1.59 1.59 0 0 1 2.43 16.68Z" fill="#ff7a1a"
    stroke="#fff" stroke-width="2.4" stroke-linejoin="round" paint-order="stroke"/>
</svg>`;
const KEYBOARD = `<svg class="keyboard" viewBox="0 0 20 14" aria-hidden="true">
  <rect x=".75" y=".75" width="18.5" height="12.5" rx="2.75"/>
  <path d="M4.2 4.7h0M7.1 4.7h0M10 4.7h0M12.9 4.7h0M15.8 4.7h0M4.2 9.3h0M7.3 9.3h5.4M15.8 9.3h0"/></svg>`;

export type AgentCursor = {
  layer: HTMLElement;
  play(cue: InputCue): Promise<void>;
  /** Show the cursor where it was before the page changed. */
  restore(point: Point | undefined): void;
  /** Forget the last position when the agent leaves the page. */
  leave(): void;
};

function part(parent: Element, className: string): HTMLElement {
  const element = document.createElement("div");
  element.className = className;
  parent.append(element);
  return element;
}

function contains(box: Box, point: Point): boolean {
  return (
    point.x >= box.x &&
    point.x <= box.x + box.width &&
    point.y >= box.y &&
    point.y <= box.y + box.height
  );
}

function focusedElement(): Element | null {
  let element = document.activeElement;
  while (element?.shadowRoot?.activeElement) element = element.shadowRoot.activeElement;
  return element;
}

function isTextField(element: Element | null): boolean {
  return (
    element instanceof HTMLTextAreaElement ||
    (element instanceof HTMLElement && element.isContentEditable) ||
    (element instanceof HTMLInputElement &&
      !/^(button|checkbox|color|file|image|radio|range|reset|submit)$/.test(element.type))
  );
}

/** Only text the page itself shows is repeated; passwords and unknown fields are dots. */
function isReadableField(element: Element | null): boolean {
  if (!element || !isTextField(element)) return false;
  if (element instanceof HTMLInputElement && element.type === "password") return false;
  const security = getComputedStyle(element).getPropertyValue("-webkit-text-security");
  return security === "" || security === "none";
}

/** The page element that fills this box, so the outline can copy its corners. */
function elementOf(box: Box): Element | null {
  const [x, y] = [box.x + box.width / 2, box.y + box.height / 2];
  let element = document.elementFromPoint(x, y);
  for (let inner = element; inner?.shadowRoot; element = inner) {
    inner = inner.shadowRoot.elementFromPoint(x, y);
    if (!inner || inner === element) break;
  }
  for (let level = 0; element && level < 10; level += 1) {
    const own = element.getBoundingClientRect();
    if (
      Math.abs(own.x - box.x) < 2 &&
      Math.abs(own.y - box.y) < 2 &&
      Math.abs(own.width - box.width) < 3 &&
      Math.abs(own.height - box.height) < 3
    ) {
      return element;
    }
    element = element.parentElement;
  }
  return null;
}

function corners(element: Element | null, box: Box): string {
  const largest = Math.min(box.width, box.height) / 2 + GAP;
  if (element instanceof HTMLInputElement && element.type === "radio") {
    return `${largest}px`;
  }
  const style = element ? getComputedStyle(element) : null;
  const radii = [
    style?.borderTopLeftRadius,
    style?.borderTopRightRadius,
    style?.borderBottomRightRadius,
    style?.borderBottomLeftRadius,
  ].map((value) => {
    const size = Number.parseFloat(value ?? "") || 0;
    const own = value?.includes("%")
      ? (size / 100) * Math.min(box.width, box.height)
      : size;
    return `${Math.min(own > 0 ? own + GAP : 5, largest)}px`;
  });
  return radii.join(" ");
}

export function createAgentCursor(): AgentCursor {
  const layer = document.createElement("div");
  layer.className = "agent";
  layer.setAttribute("popover", "manual");
  layer.setAttribute("aria-hidden", "true");
  layer.dataset.hidden = "";
  const target = part(layer, "target");
  const echo = part(target, "echo");
  // Two nested boxes with different easing turn a straight move into a natural curve.
  const across = part(layer, "cursor-x");
  const down = part(across, "cursor-y");
  const tag = part(down, "tag");
  down.insertAdjacentHTML("beforeend", ARROW);
  const arrow = down.lastElementChild as SVGElement;

  let at: Point | null = null;
  let marked: { box: Box; element: Element | null } | null = null;
  let typed = "";
  let tagRest: ReturnType<typeof setTimeout> | undefined;
  let targetRest: ReturnType<typeof setTimeout> | undefined;

  const still = (): boolean =>
    document.hidden || matchMedia("(prefers-reduced-motion: reduce)").matches;

  function place(point: Point): void {
    at = {
      x: Math.min(Math.max(point.x, 0), innerWidth - 1),
      y: Math.min(Math.max(point.y, 0), innerHeight - 1),
    };
    across.style.transform = `translateX(${at.x}px)`;
    down.style.transform = `translateY(${at.y}px)`;
    delete layer.dataset.hidden;
  }

  /** Come back on top of any dialog the page opened since the last move. */
  function raise(): void {
    if (!layer.isConnected || typeof layer.showPopover !== "function") return;
    layer.hidePopover();
    layer.showPopover();
  }

  async function moveTo(point: Point): Promise<void> {
    // The first move starts at the status pill, where the agent lives.
    const from = at ?? { x: innerWidth / 2, y: innerHeight - 40 };
    raise();
    place(point);
    const to = at ?? point;
    const distance = Math.hypot(to.x - from.x, to.y - from.y);
    if (distance < 2 || still()) return;
    const duration = Math.min(150 + distance * 0.22, 360);
    const moves = [
      across.animate(
        { transform: [`translateX(${from.x}px)`, `translateX(${to.x}px)`] },
        { duration, easing: "cubic-bezier(0.3, 0.7, 0.2, 1)" },
      ),
      down.animate(
        { transform: [`translateY(${from.y}px)`, `translateY(${to.y}px)`] },
        { duration, easing: "cubic-bezier(0.5, 0, 0.15, 1)" },
      ),
    ];
    await Promise.allSettled(moves.map((move) => move.finished));
  }

  function frame(box: Box, gap = GAP): Record<string, string> {
    return {
      left: `${box.x - gap}px`,
      top: `${box.y - gap}px`,
      width: `${box.width + 2 * gap}px`,
      height: `${box.height + 2 * gap}px`,
    };
  }

  function unmark(): void {
    clearTimeout(targetRest);
    marked = null;
    delete target.dataset.shown;
  }

  /** Keep the outline on its element while the page scrolls or moves it. */
  function follow(): void {
    const current = marked;
    if (!current || !layer.isConnected) return;
    if (current.element) {
      const own = current.element.getBoundingClientRect();
      if (!current.element.isConnected || own.width === 0 || own.height === 0) {
        unmark();
        // Some pages swap the field for another one while the agent types.
        const field = focusedElement();
        if (typed && isTextField(field)) followFocus(field);
        if (marked) rest();
        return;
      }
      const { box } = current;
      if (own.x !== box.x || own.y !== box.y || own.width !== box.width) {
        current.box = { x: own.x, y: own.y, width: own.width, height: own.height };
        Object.assign(target.style, frame(current.box));
      }
    }
    requestAnimationFrame(follow);
  }

  function mark(box: Box, element: Element | null): void {
    unmark();
    // A frame around most of the page would point at nothing.
    if (box.width * box.height > innerWidth * innerHeight * 0.6) return;
    marked = { box, element };
    Object.assign(target.style, frame(box), { borderRadius: corners(element, box) });
    target.dataset.shown = "";
    if (!still()) {
      target.animate([frame(box, GAP + 8), frame(box)], {
        duration: 260,
        easing: "cubic-bezier(0.16, 1, 0.3, 1)",
      });
    }
    requestAnimationFrame(follow);
  }

  function press(): void {
    if (document.hidden) return;
    if (!still()) {
      arrow.animate(
        { transform: ["scale(1)", "scale(0.84)", "scale(1)"] },
        { duration: 220, easing: "cubic-bezier(0.3, 0.7, 0.2, 1)" },
      );
      echo.animate(
        {
          boxShadow: ["0 0 0 0 rgb(255 122 26 / 60%)", "0 0 0 8px rgb(255 122 26 / 0%)"],
        },
        { duration: 480, easing: "cubic-bezier(0.16, 1, 0.3, 1)" },
      );
    }
    target.animate(
      { backgroundColor: ["rgb(255 122 26 / 16%)", "rgb(255 122 26 / 0%)"] },
      { duration: 420, easing: "ease-out" },
    );
    rest();
  }

  function rest(): void {
    clearTimeout(targetRest);
    targetRest = setTimeout(unmark, PRESSED_REST_MS);
  }

  function hush(): void {
    clearTimeout(tagRest);
    delete tag.dataset.shown;
    typed = "";
  }

  function say(kind: "text" | "key" | "scroll", words: string[]): void {
    if (!at) return;
    if (tag.dataset.kind !== kind || tag.childElementCount !== words.length + 1) {
      tag.dataset.kind = kind;
      tag.innerHTML = KEYBOARD;
      words.forEach(() => part(tag, "word"));
    }
    words.forEach((word, index) => {
      (tag.children[index + 1] as HTMLElement).dataset.word = word;
    });
    // Beside the outline, never over the element that is being used.
    const bottom = marked ? marked.box.y + marked.box.height + GAP : at.y + 22;
    const top = marked ? marked.box.y - GAP : at.y;
    const above = bottom + TAG_ROOM.y > innerHeight;
    tag.style.top = `${above ? top - 38 - at.y : bottom + 8 - at.y}px`;
    layer.toggleAttribute("data-flip-x", at.x > innerWidth - TAG_ROOM.x);
    tag.dataset.shown = "";
    clearTimeout(tagRest);
    tagRest = setTimeout(hush, TAG_REST_MS);
    if (kind !== "scroll") rest();
  }

  /** Rest near the lower right corner, beside the words of an element, not on them. */
  function restingPoint(box: Box, element: Element | null): Point {
    const inset = Math.min(isTextField(element) ? 40 : 16, box.width * 0.28);
    return { x: box.x + box.width - inset, y: box.y + box.height * 0.7 };
  }

  async function goTo(box: Box): Promise<void> {
    const element = elementOf(box);
    mark(box, element);
    await moveTo(restingPoint(box, element));
  }

  /** Typing starts in the focused field even when the agent did not click it. */
  function followFocus(element: Element | null): void {
    if (!element || element === document.body || element.tagName === "IFRAME") return;
    const { x, y, width, height } = element.getBoundingClientRect();
    if (width === 0 || height === 0) return;
    const box = { x, y, width, height };
    if (!marked && at && contains(box, at)) mark(box, element);
    else if (!at || !contains(box, at)) void goTo(box);
  }

  return {
    layer,
    async play(cue) {
      switch (cue.kind) {
        case "target":
          hush();
          await goTo(cue.box);
          if (cue.press) press();
          return;
        case "point": {
          // The real click lands inside the outlined element: the cursor is there already.
          if (!marked || !contains(marked.box, cue)) {
            hush();
            unmark();
            await moveTo(cue);
          }
          if (cue.press) press();
          return;
        }
        case "text": {
          const field = focusedElement();
          // Some pages replace their search box as soon as it is used.
          if (!typed || !marked) followFocus(field);
          typed += isReadableField(field)
            ? cue.text.replace(/\s/g, " ")
            : "•".repeat([...cue.text].length);
          const shown = [...typed];
          say("text", [
            shown.length > TAG_CHARS ? `…${shown.slice(-TAG_CHARS).join("")}` : typed,
          ]);
          return;
        }
        case "key":
          if (!typed) followFocus(focusedElement());
          typed = "";
          say("key", cue.keys);
          return;
        case "scroll":
          typed = "";
          if (!at) void moveTo({ x: innerWidth / 2, y: innerHeight / 2 });
          say("scroll", [`Scrolling ${cue.direction}`]);
      }
    },
    restore(point) {
      if (at || !point) return;
      raise();
      place(point);
    },
    leave() {
      at = null;
      hush();
      unmark();
      layer.dataset.hidden = "";
    },
  };
}
