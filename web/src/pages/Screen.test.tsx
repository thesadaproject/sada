// @vitest-environment happy-dom
import { act, cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "../i18n";

const playStreamMock = vi.fn();
vi.mock("../streamPlayer", () => ({
  playStream: (...args: unknown[]) => playStreamMock(...args),
}));

import Screen from "./Screen";
import { CREDENTIAL_KEY } from "../screen/state";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("Screen receiver page (/ecran)", () => {
  const fetchMock = vi.fn();

  beforeEach(() => {
    localStorage.clear();
    delete window.SadaHost;
    window.history.replaceState(null, "", "/ecran");
    playStreamMock.mockReset();
    playStreamMock.mockReturnValue(() => undefined);
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it("starts pairing with mosque_hint when ?hint= is present and never calls /api/v1/session", async () => {
    fetchMock.mockImplementation((url: string) => {
      if (url === "/api/v1/screen/pair/start") {
        return Promise.resolve(jsonResponse({
          device_code: "dev-code-1",
          user_code: "abcd2345",
          expires_in: 600,
          interval: 5,
        }));
      }
      return Promise.resolve(jsonResponse({ status: "pending", interval: 5, expires_in: 595 }));
    });

    render(
      <MemoryRouter initialEntries={["/ecran?hint=mosquee-noor"]}>
        <Screen />
      </MemoryRouter>,
    );

    const code = await screen.findByTestId("pairing-code");
    expect(code.textContent).toBe("ABCD-2345");
    expect(screen.getByText(/Tapez ce code dans la console Sada/)).toBeTruthy();
    expect(screen.getByText(/Ou acceptez cet écran depuis Sada Studio, dans la mosquée\./)).toBeTruthy();

    const startCall = fetchMock.mock.calls.find(([u]) => u === "/api/v1/screen/pair/start");
    expect(startCall).toBeDefined();
    expect(JSON.parse(String(startCall?.[1]?.body))).toEqual({ mosque_hint: "mosquee-noor" });
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/session"))).toBe(false);
  });

  it("bootstraps #cred= into localStorage, clears fragment, and plays live stream, switching to HLS when audio is turned on", async () => {
    const onState = vi.fn();
    window.SadaHost = { onState };
    window.history.replaceState(null, "", "/ecran?debug=1#cred=sscr_42.tok123");

    let pollCount = 0;
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      if (url === "/api/v1/screen/state") {
        const headers = init?.headers as Record<string, string> | undefined;
        expect(headers?.Authorization).toBe("Bearer sscr_42.tok123");
        pollCount += 1;
        return Promise.resolve(jsonResponse({
          name: "Salle femmes",
          mosque: { name: "Mosquée Al-Nour", slug: "al-nour" },
          live: true,
          since: "2026-12-09T12:00:00Z",
          audio: pollCount > 1,
          idle: "prayer_times",
          poll_s: 1,
          rev: pollCount,
        }));
      }
      return Promise.resolve(new Response("", { status: 404 }));
    });

    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval"] });

    render(
      <MemoryRouter initialEntries={["/ecran?debug=1"]}>
        <Screen />
      </MemoryRouter>,
    );

    await act(async () => { await Promise.resolve(); await Promise.resolve(); });

    expect(localStorage.getItem(CREDENTIAL_KEY)).toBe("sscr_42.tok123");
    expect(window.location.hash).toBe("");
    expect(onState).toHaveBeenCalledTimes(1);
    expect(playStreamMock).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("debug-overlay").textContent).toContain("live");

    expect(playStreamMock.mock.calls[0][1]).toMatchObject({ preferHls: false });

    // Next poll turns audio on: WebRTC carries no AAC, so the player is rebuilt once, on HLS.
    await act(async () => {
      vi.advanceTimersByTime(1100);
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(pollCount).toBe(2);
    expect(playStreamMock).toHaveBeenCalledTimes(2);
    expect(playStreamMock.mock.calls[1][1]).toMatchObject({ preferHls: true });
  });

  it("forgets credential, notifies SadaHost, and returns to pairing on 401", async () => {
    const onCredential = vi.fn();
    window.SadaHost = { onCredential };
    localStorage.setItem(CREDENTIAL_KEY, "sscr_9.revoked");

    fetchMock.mockImplementation((url: string) => {
      if (url === "/api/v1/screen/state") {
        return Promise.resolve(jsonResponse({ error: "revoked", code: "revoked" }, 401));
      }
      if (url === "/api/v1/screen/pair/start") {
        return Promise.resolve(jsonResponse({
          device_code: "dev-2",
          user_code: "WXYZ6789",
          expires_in: 600,
          interval: 5,
        }));
      }
      return Promise.resolve(jsonResponse({ status: "pending", interval: 5, expires_in: 595 }));
    });

    render(
      <MemoryRouter initialEntries={["/ecran"]}>
        <Screen />
      </MemoryRouter>,
    );

    const code = await screen.findByTestId("pairing-code");
    expect(code.textContent).toBe("WXYZ-6789");
    expect(localStorage.getItem(CREDENTIAL_KEY)).toBeNull();
    expect(onCredential).toHaveBeenCalledWith("");
  });

  it("calls SadaHost.idle() and stays black in ?host=android&overlay=1 when idle", async () => {
    const idle = vi.fn();
    window.SadaHost = { idle };
    localStorage.setItem(CREDENTIAL_KEY, "sscr_5.valid");

    fetchMock.mockImplementation((url: string) => {
      if (url === "/api/v1/screen/state") {
        return Promise.resolve(jsonResponse({
          name: "Box Mawaqit",
          mosque: { name: "Mosquée Al-Nour", slug: "al-nour" },
          live: false,
          since: null,
          audio: false,
          idle: "prayer_times",
          poll_s: 5,
          rev: 1,
        }));
      }
      return Promise.resolve(new Response("ok", { status: 200 }));
    });

    render(
      <MemoryRouter initialEntries={["/ecran?host=android&overlay=1"]}>
        <Screen />
      </MemoryRouter>,
    );

    await act(async () => { await Promise.resolve(); await Promise.resolve(); });

    expect(idle).toHaveBeenCalledTimes(1);
    expect(document.querySelector("iframe")).toBeNull();
  });

  it("shows the discreet offline badge, keeping the idle screen, after two failed polls in a row", async () => {
    localStorage.setItem(CREDENTIAL_KEY, "sscr_5.valid");
    let stateCalls = 0;

    fetchMock.mockImplementation((url: string) => {
      if (url === "/api/v1/screen/state") {
        stateCalls += 1;
        if (stateCalls === 1) {
          return Promise.resolve(jsonResponse({
            name: "Hall",
            mosque: { name: "Mosquée Al-Nour", slug: "al-nour" },
            live: false,
            since: null,
            audio: false,
            idle: "black",
            poll_s: 1,
            rev: 1,
          }));
        }
        return Promise.reject(new Error("network down"));
      }
      return Promise.resolve(new Response("", { status: 404 }));
    });

    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval"] });

    render(
      <MemoryRouter initialEntries={["/ecran"]}>
        <Screen />
      </MemoryRouter>,
    );

    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    expect(screen.getByText("Mosquée Al-Nour")).toBeTruthy();
    expect(screen.queryByTestId("offline-badge")).toBeNull();

    const nextPoll = async () => {
      await act(async () => {
        vi.advanceTimersByTime(1100);
        await Promise.resolve();
        await Promise.resolve();
      });
    };

    // One failed poll is not an outage: nothing shows yet.
    await nextPoll();
    expect(screen.queryByTestId("offline-badge")).toBeNull();

    await nextPoll();
    expect(screen.getByText("Mosquée Al-Nour")).toBeTruthy();
    expect(screen.getByTestId("offline-badge").textContent).toContain("Reconnexion");
  });
});
