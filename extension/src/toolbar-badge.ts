import type { ExtensionSnapshot } from "./protocol";

export type ToolbarBadge = { text: string; title: string };

/** What the toolbar icon says while the panel may be closed during a long task. */
export function toolbarBadge(
  snapshot: Pick<ExtensionSnapshot, "pendingApproval" | "lastResult">,
  unseenResult: boolean,
): ToolbarBadge {
  if (snapshot.pendingApproval)
    return { text: "!", title: "BROWSKI needs your approval to continue" };
  if (unseenResult && snapshot.lastResult) {
    const verified = snapshot.lastResult.outcome === "verified_success";
    return verified
      ? { text: "1", title: "BROWSKI finished your task" }
      : { text: "1", title: "BROWSKI stopped. Open the panel to see the result" };
  }
  return { text: "", title: "Open BROWSKI panel" };
}
