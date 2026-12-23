import {
  CHECK_NOTICE_CHANNEL,
  type CheckNotice,
  type PlannedCheck,
} from "./planned-checks";

/**
 * Brings a finished check to the user: a slip on the page they are looking at, and a
 * system notification when Chrome is not in front or that page cannot show one.
 */

const ALARM = "browski-planned-checks";
const NOTIFICATION_ID = "browski-check";
const PENDING_KEY = "hasPlannedChecks";

export type CheckAlertDependencies = {
  /** Reconnects to the local runtime, which starts it when needed. */
  connect: () => void;
  connected: () => boolean;
};

export class CheckAlerts {
  private pageTab: number | undefined;

  constructor(private readonly dependencies: CheckAlertDependencies) {}

  /** Listeners must be registered while the service worker starts. */
  register(): void {
    chrome.alarms.onAlarm.addListener((alarm) => {
      if (alarm.name === ALARM) void this.keepConnected();
    });
    // Without this listener Chrome would not start the worker when it is opened again.
    chrome.runtime.onStartup.addListener(() => void this.keepConnected());
    chrome.notifications.onClicked.addListener((id) => {
      if (id !== NOTIFICATION_ID) return;
      chrome.notifications.clear(id);
      void focusLastWindow();
    });
    chrome.runtime.onMessage.addListener((message, sender) => {
      const windowId = sender.tab?.windowId;
      if (sender.id !== chrome.runtime.id || windowId === undefined) return false;
      if (message?.type === "check.details") {
        // Chrome opens the panel only while the click is being handled: no await before.
        void chrome.sidePanel.open({ windowId }).catch(() => undefined);
      } else if (message?.type === "check.page") {
        void this.showPage();
      }
      return false;
    });
    // Chrome was restarted, or the worker was stopped, while checks were planned.
    void this.keepConnected();
  }

  /** Checks only run while the runtime is connected, even if the panel stays closed. */
  async plan(checks: readonly PlannedCheck[]): Promise<void> {
    if (checks.length > 0) {
      await chrome.storage.local.set({ [PENDING_KEY]: true });
      if (!(await chrome.alarms.get(ALARM))) {
        await chrome.alarms.create(ALARM, { periodInMinutes: 1 });
      }
    } else {
      await chrome.storage.local.remove(PENDING_KEY);
      await chrome.alarms.clear(ALARM);
    }
  }

  async notify(notice: CheckNotice, tabId: number | undefined): Promise<void> {
    this.pageTab = tabId;
    const window = await chrome.windows
      .getLastFocused({ populate: true, windowTypes: ["normal"] })
      .catch(() => undefined);
    const current = window?.tabs?.find((tab) => tab.active)?.id;
    const shown =
      current !== undefined &&
      (await chrome.tabs
        .sendMessage(current, {
          type: CHECK_NOTICE_CHANNEL,
          notice,
          canShowPage: tabId !== undefined && tabId !== current,
        })
        .then((reply) => reply === true)
        .catch(() => false));
    if (shown && window?.focused) return;
    await chrome.notifications.create(NOTIFICATION_ID, {
      type: "basic",
      iconUrl: chrome.runtime.getURL("/icon/128.png"),
      title: notice.title,
      message: notice.text || notice.label,
      contextMessage: notice.note ?? "BROWSKI",
      requireInteraction: notice.kind === "approval",
    });
  }

  private async keepConnected(): Promise<void> {
    const stored = await chrome.storage.local.get([PENDING_KEY, "autoConnectNativeHost"]);
    if (!stored[PENDING_KEY]) return;
    if (!(await chrome.alarms.get(ALARM))) {
      await chrome.alarms.create(ALARM, { periodInMinutes: 1 });
    }
    // Turning automatic connection off is the user's explicit choice.
    if (stored.autoConnectNativeHost !== false && !this.dependencies.connected()) {
      this.dependencies.connect();
    }
  }

  private async showPage(): Promise<void> {
    if (this.pageTab === undefined) return;
    try {
      const tab = await chrome.tabs.update(this.pageTab, { active: true });
      if (tab?.windowId !== undefined) {
        await chrome.windows.update(tab.windowId, { focused: true });
      }
    } catch {
      // The checked tab was closed since; the panel still has the result.
    }
  }
}

async function focusLastWindow(): Promise<void> {
  const window = await chrome.windows
    .getLastFocused({ windowTypes: ["normal"] })
    .catch(() => undefined);
  if (window?.id !== undefined) await chrome.windows.update(window.id, { focused: true });
}
