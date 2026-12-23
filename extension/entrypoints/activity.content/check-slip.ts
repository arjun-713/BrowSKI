import type { CheckNotice } from "../../src/planned-checks";

// A slip torn from the panel's receipt. It stays until the user closes it, because the
// answer they waited for must not disappear while they look away.
const STYLE = `
  :host { all: initial; }
  .slip {
    position: fixed;
    top: 16px;
    right: 16px;
    z-index: 2147483647;
    box-sizing: border-box;
    width: min(352px, calc(100vw - 32px));
    padding: 14px 16px 12px;
    border: 1px solid #4b453d;
    border-radius: 12px;
    color: #efe9dd;
    background: #1a1815;
    box-shadow: 0 18px 44px -12px rgb(0 0 0 / 55%), 0 2px 8px rgb(0 0 0 / 25%);
    font: 400 14px/1.5 ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif;
    text-align: left;
    animation: feed 360ms cubic-bezier(0.16, 1, 0.3, 1) both;
  }
  .slip[data-kind="approval"] { border-color: #ff7a1a; background: #2b1a0e; }
  .head { display: flex; align-items: center; gap: 8px; }
  .title { flex: 1; margin: 0; font-size: 14px; font-weight: 600; line-height: 1.35; }
  .slip[data-kind="approval"] .title { color: #ff9a4d; }
  .label {
    margin: 2px 0 0;
    overflow: hidden;
    color: #a39b8e;
    font-size: 12.5px;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .text {
    display: -webkit-box;
    margin: 10px 0 0;
    padding-top: 10px;
    border-top: 1px dashed #4b453d;
    overflow: hidden;
    overflow-wrap: anywhere;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 7;
  }
  .note { margin: 6px 0 0; color: #a39b8e; font-size: 12.5px; }
  .row { display: flex; gap: 8px; margin-top: 12px; }
  button {
    height: 32px;
    padding: 0 12px;
    border: 1px solid #4b453d;
    border-radius: 8px;
    color: #efe9dd;
    background: transparent;
    font: 600 12.5px/1 ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif;
    cursor: pointer;
  }
  button:hover { background: #2d2924; }
  button:focus-visible { outline: 2px solid #ff9a4d; outline-offset: 2px; }
  .slip[data-kind="approval"] .details {
    border-color: #ff7a1a;
    color: #1b0d03;
    background: #ff7a1a;
  }
  .close { display: grid; place-items: center; width: 28px; height: 28px; padding: 0; border: 0; }
  .close svg { width: 14px; height: 14px; }
  ::selection { color: #1b0d03; background: #ff9a4d; }
  @keyframes feed { from { opacity: 0; transform: translateY(-14px); } }
  @media (prefers-reduced-motion: reduce) { .slip { animation: none; } }
`;

export type CheckSlipActions = { onDetails: () => void; onShowPage: () => void };

/** Shows the newest update of a planned check on the page the user is looking at. */
export function createCheckSlip(actions: CheckSlipActions) {
  let host: HTMLElement | null = null;

  function close(): void {
    host?.remove();
    host = null;
  }

  function show(notice: CheckNotice, canShowPage: boolean): void {
    close();
    host = document.createElement("div");
    host.id = "browski-check-slip";
    // A running agent must not take this for page content.
    host.setAttribute("data-browser-use-exclude", "true");
    // Page scripts cannot read a closed shadow root, and the answer may be private.
    const root = host.attachShadow({ mode: "closed" });
    const style = document.createElement("style");
    style.textContent = STYLE;
    const slip = element("section", "slip");
    slip.dataset.kind = notice.kind;
    slip.setAttribute("role", notice.kind === "approval" ? "alert" : "status");
    slip.setAttribute("aria-label", "BROWSKI update");

    const head = element("div", "head");
    const closeButton = button("close", "", close);
    closeButton.setAttribute("aria-label", "Close");
    closeButton.innerHTML =
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="m6 6 12 12M6 18 18 6"/></svg>';
    head.append(element("p", "title", notice.title), closeButton);

    const row = element("div", "row");
    row.append(
      button("details", notice.kind === "approval" ? "Review" : "See details", () => {
        actions.onDetails();
        close();
      }),
    );
    if (canShowPage) {
      row.append(
        button("page", "Go to page", () => {
          actions.onShowPage();
          close();
        }),
      );
    }
    slip.append(
      head,
      element("p", "label", notice.label),
      element("p", "text", notice.text),
    );
    if (notice.note) slip.append(element("p", "note", notice.note));
    slip.append(row);
    root.append(style, slip);
    document.documentElement.append(host);
  }

  return { show, close };
}

function element(tag: string, className: string, text = ""): HTMLElement {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = text;
  return node;
}

function button(className: string, label: string, onClick: () => void): HTMLElement {
  const node = element("button", className, label);
  node.setAttribute("type", "button");
  node.addEventListener("click", (event) => {
    // Only a real click counts; a page cannot press these buttons.
    if (event.isTrusted) onClick();
  });
  return node;
}
