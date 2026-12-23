import { useState } from "react";

const CLAMP_FROM_CHARS = 110;

/** The user's task at the top of the tape. A long one folds so the work stays in view. */
export function OrderLine({ task }: { task: string }) {
  const [open, setOpen] = useState(false);
  const long = task.length > CLAMP_FROM_CHARS || task.split("\n").length > 3;
  return (
    <article className="user-message" aria-label="Your task">
      <p className={long && !open ? "is-clamped" : undefined}>{task}</p>
      {long && (
        <button className="text-button" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? "Show less" : "Show full task"}
        </button>
      )}
    </article>
  );
}
