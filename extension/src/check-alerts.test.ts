import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CheckAlerts } from "./check-alerts";
import type { CheckNotice, PlannedCheck } from "./planned-checks";

const notice: CheckNotice = {
  kind: "result",
  title: "Check finished",
  label: "Queue",
  text: "You are at place 41.",
};
const planned = [{ checkId: "c" }] as PlannedCheck[];

function chromeStub(options: { focused: boolean; pageShows: boolean }) {
  const stored: Record<string, unknown> = {};
  const alarms = new Set<string>();
  return {
    stored,
    api: {
      runtime: {
        id: "browski",
        getURL: (path: string) => `chrome-extension://browski${path}`,
        onMessage: { addListener: vi.fn() },
        onStartup: { addListener: vi.fn() },
      },
      alarms: {
        onAlarm: { addListener: vi.fn() },
        get: vi.fn(async (name: string) => (alarms.has(name) ? { name } : undefined)),
        create: vi.fn(async (name: string) => void alarms.add(name)),
        clear: vi.fn(async (name: string) => alarms.delete(name)),
      },
      storage: {
        local: {
          get: vi.fn(async () => ({ ...stored })),
          set: vi.fn(async (values: object) => void Object.assign(stored, values)),
          remove: vi.fn(async (key: string) => void delete stored[key]),
        },
      },
      notifications: { onClicked: { addListener: vi.fn() }, create: vi.fn(async () => "") },
      windows: {
        getLastFocused: vi.fn(async () => ({
          id: 1,
          focused: options.focused,
          tabs: [
            { id: 4, active: false },
            { id: 5, active: true },
          ],
        })),
      },
      tabs: {
        sendMessage: vi.fn(async () => {
          if (!options.pageShows) throw new Error("No receiver on this page");
          return true;
        }),
      },
    },
  };
}

describe("CheckAlerts", () => {
  const connect = vi.fn();
  beforeEach(() => connect.mockReset());
  afterEach(() => vi.unstubAllGlobals());

  function alertsWith(options = { focused: true, pageShows: true }, connected = false) {
    const stub = chromeStub(options);
    vi.stubGlobal("chrome", stub.api);
    return { ...stub, alerts: new CheckAlerts({ connect, connected: () => connected }) };
  }

  it.each([
    { focused: true, pageShows: true, notification: false },
    { focused: false, pageShows: true, notification: true },
    { focused: true, pageShows: false, notification: true },
  ])(
    "reaches the user with Chrome in front: $focused, page allows a slip: $pageShows",
    async ({ notification, ...options }) => {
      const { alerts, api } = alertsWith(options);
      await alerts.notify(notice, 4);
      expect(api.tabs.sendMessage).toHaveBeenCalledWith(
        5,
        expect.objectContaining({ notice, canShowPage: true }),
      );
      expect(api.notifications.create.mock.calls.length).toBe(notification ? 1 : 0);
    },
  );

  it("reconnects after a Chrome restart only while checks are planned", async () => {
    const { alerts, api, stored } = alertsWith();
    alerts.register();
    await vi.waitFor(() => expect(api.storage.local.get).toHaveBeenCalled());
    expect(connect).not.toHaveBeenCalled();

    await alerts.plan(planned);
    expect(api.alarms.create).toHaveBeenCalledOnce();
    alerts.register();
    await vi.waitFor(() => expect(connect).toHaveBeenCalledOnce());

    stored.autoConnectNativeHost = false;
    alerts.register();
    await alerts.plan([]);
    expect(api.alarms.clear).toHaveBeenCalledOnce();
    alerts.register();
    await vi.waitFor(() => expect(api.storage.local.get).toHaveBeenCalledTimes(4));
    expect(connect).toHaveBeenCalledOnce();
  });
});
