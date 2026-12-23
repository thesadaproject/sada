// @vitest-environment happy-dom
import { act, cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import fatiha from "../../public/quran/1.json";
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

    expect(playStreamMock.mock.calls[0][1]).toMatchObject({ preferHls: false, directUrl: "/api/v1/screen/direct" });

    // Next poll turns audio on: WebRTC carries no AAC, so the player is rebuilt once, on HLS.
    await act(async () => {
      vi.advanceTimersByTime(1100);
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(pollCount).toBe(2);
    expect(playStreamMock).toHaveBeenCalledTimes(2);
    expect(playStreamMock.mock.calls[1][1]).toMatchObject({ preferHls: true, directUrl: "/api/v1/screen/direct" });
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

  /** A paired screen during a live; `recitation` answers /screen/recitation, `poll` can change the state. */
  function liveScreen(recitation: () => unknown, setting: (poll: number) => boolean = () => true) {
    localStorage.setItem(CREDENTIAL_KEY, "sscr_5.valid");
    let polls = 0;
    fetchMock.mockImplementation((url: string) => {
      if (url === "/api/v1/screen/state") {
        polls += 1;
        return Promise.resolve(jsonResponse({
          name: "Salle",
          mosque: { name: "Mosquée Exemple", slug: "exemple" },
          live: true,
          since: null,
          audio: false,
          idle: "black",
          poll_s: 5,
          rev: polls,
          recitation_screens: setting(polls),
        }));
      }
      if (url === "/api/v1/screen/recitation") return Promise.resolve(jsonResponse(recitation()));
      if (url.startsWith("/quran/1.json?v=")) return Promise.resolve(jsonResponse(fatiha));
      return Promise.resolve(new Response("", { status: 404 }));
    });
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval"] });
    render(
      <MemoryRouter initialEntries={["/ecran"]}>
        <Screen />
      </MemoryRouter>,
    );
  }

  const following = (position: { surah: number; ayah: number; word: number } | null) => ({
    enabled: true,
    live: true,
    position,
    age_ms: position ? 100 : null,
  });
  const tick = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
  const videoBox = () => screen.getByTestId("video-box").className;

  it("puts the recited verse beside the picture without ever remounting the player", async () => {
    let position: { surah: number; ayah: number; word: number } | null = null;
    liveScreen(() => following(position));
    await tick(0);
    const video = document.querySelector("video");
    expect(videoBox()).toContain("w-full");
    expect(screen.getByTestId("quran-follow").dataset.visible).toBe("false");

    position = { surah: 1, ayah: 2, word: 3 };
    await tick(1000);
    expect(videoBox()).toContain("w-[32%]");
    expect(screen.getByTestId("quran-follow").dataset.visible).toBe("true");
    expect(screen.getByTestId("quran-ref").textContent).toBe("1:2");

    // Ruku and sujud: the text fades, the layout is held 90 s, then the picture takes the screen back.
    position = null;
    await tick(1000);
    expect(screen.getByTestId("quran-follow").dataset.visible).toBe("false");
    await tick(89_000);
    expect(videoBox()).toContain("w-[32%]");
    await tick(2000);
    expect(videoBox()).toContain("w-full");

    expect(document.querySelector("video")).toBe(video);
    expect(playStreamMock).toHaveBeenCalledTimes(1);
  });

  /** A paired screen during a khutba captioned in French; `captions` answers /screen/captions. */
  function captionedScreen(
    captions: (after: number) => unknown,
    { entry = "/ecran", enabled = (): boolean => true, recitation = () => following(null) as unknown, running = true } = {},
  ) {
    localStorage.setItem(CREDENTIAL_KEY, "sscr_5.valid");
    fetchMock.mockImplementation((url: string) => {
      if (url === "/api/v1/screen/state") {
        return Promise.resolve(jsonResponse({
          name: "Salle", mosque: { name: "Mosquée Exemple", slug: "exemple" }, live: true, since: null, audio: false,
          idle: "black", poll_s: 5, rev: 1, recitation_screens: true, captions_screens: enabled(),
          captions_live: running,
        }));
      }
      if (url === "/api/v1/screen/recitation") return Promise.resolve(jsonResponse(recitation()));
      const after = /^\/api\/v1\/screen\/captions\?after=(\d+)$/.exec(url);
      if (after) return Promise.resolve(jsonResponse(captions(Number(after[1]))));
      if (url.startsWith("/quran/1.json?v=")) return Promise.resolve(jsonResponse(fatiha));
      return Promise.resolve(new Response("", { status: 404 }));
    });
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"] });
    render(
      <MemoryRouter initialEntries={[entry]}>
        <Screen />
      </MemoryRouter>,
    );
  }
  const said = (seq: number, text: string, ref: string | null = null) => ({
    seq, text, kind: ref ? "verse" : "speech", ref, age_ms: 0,
  });
  const captionsOf = (segments: { seq: number }[], seq = segments.at(-1)?.seq ?? 0) => (after: number) => ({
    enabled: true, live: true, lang: "fr", seq, segments: segments.filter((s) => s.seq > after),
  });
  const shown = () => [...screen.getByTestId("captions-panel").querySelectorAll("p[class*=leading]")];

  it("subtitles the full picture with what was just said, without remounting the player", async () => {
    let segments = [said(1, "Une"), said(2, "Deux"), said(3, "Trois")];
    captionedScreen((after) => captionsOf(segments)(after));
    await tick(0);
    const video = document.querySelector("video");
    await tick(100);
    expect(videoBox()).toContain("w-full");
    expect(shown().map((l) => l.textContent)).toEqual(["Une", "Deux"]);
    expect(screen.getByText("Traduction automatique")).toBeTruthy();
    await tick(2000);
    expect(shown().map((l) => l.textContent)).toEqual(["Trois"]);

    // A verse stands alone, with its reference, and stays although speech follows at once.
    segments = [...segments, said(4, "Craignez Allah", "33:70"), said(5, "Courte")];
    await tick(2000);
    expect(shown().map((l) => l.textContent)).toEqual(["Craignez Allah"]);
    expect(screen.getByTestId("captions-panel").textContent).toContain("33:70");
    await tick(2000);
    expect(shown().map((l) => l.textContent)).toEqual(["Courte"]);

    // Nothing said any more: nothing is left over the picture.
    await tick(21_000);
    expect(shown()).toHaveLength(0);
    expect(screen.queryByText("Traduction automatique")).toBeNull();
    expect(videoBox()).toContain("w-full");
    expect(document.querySelector("video")).toBe(video);
    expect(playStreamMock).toHaveBeenCalledTimes(1);
  });

  it("takes the subtitles off as soon as the prayer is on air, and starts clean afterwards", async () => {
    let captions = captionsOf([said(1, "Une phrase"), said(2, "x".repeat(140)), said(3, "En attente")]);
    let khutba = true;
    captionedScreen((after) => ({ ...captions(after), khutba }));
    await tick(100);
    expect(shown().length).toBeGreaterThan(0);
    khutba = false;
    captions = captionsOf([], 3);
    await tick(1100);
    expect(screen.queryByTestId("captions-panel")).toBeNull();
    khutba = true;
    await tick(1100);
    expect(shown()).toHaveLength(0);
    captions = captionsOf([said(4, "De retour")]);
    await tick(1100);
    expect(shown().map((l) => l.textContent)).toEqual(["De retour"]);
    expect(playStreamMock).toHaveBeenCalledTimes(1);
  });

  it("starts again from zero when the server's numbers went back", async () => {
    let answer = captionsOf([said(8, "Avant")]);
    captionedScreen((after) => answer(after));
    await tick(100);
    expect(shown()).toHaveLength(1);
    answer = captionsOf([said(1, "Après")]);
    await tick(1100);
    expect(shown().at(-1)?.textContent).toBe("Après");
  });

  it("gives way to a recitation being followed", async () => {
    captionedScreen(captionsOf([said(1, "Une")]), { recitation: () => following({ surah: 1, ayah: 2, word: 1 }) });
    await tick(1000);
    expect(screen.queryByTestId("captions-panel")).toBeNull();
    expect(screen.getByTestId("quran-follow").dataset.visible).toBe("true");
  });

  it("lite: text only while captions are on, no player at all", async () => {
    let current = captionsOf([], 0);
    captionedScreen((after) => current(after), { entry: "/ecran?lite=1" });
    await tick(1000);
    expect(screen.getByText("Traduction automatique")).toBeTruthy();
    expect(screen.getByText("En attente de la traduction…")).toBeTruthy();
    expect(document.querySelector("video")).toBeNull();
    expect(playStreamMock).not.toHaveBeenCalled();
    current = captionsOf([said(1, "Première phrase")]);
    await tick(1000);
    expect(screen.queryByText("En attente de la traduction…")).toBeNull();
    expect(screen.getByText("Première phrase")).toBeTruthy();
  });

  it("lite: the picture during a class, when nothing is being captioned", async () => {
    captionedScreen(captionsOf([], 0), { entry: "/ecran?lite=1", running: false });
    await tick(1000);
    expect(document.querySelector("video")).toBeTruthy();
    expect(screen.queryByText("Traduction automatique")).toBeNull();
  });

  it("lite: the normal page when captions are off", async () => {
    captionedScreen(captionsOf([], 0), { entry: "/ecran?lite=1", enabled: () => false });
    await tick(1000);
    expect(document.querySelector("video")).toBeTruthy();
    expect(playStreamMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls.some(([u]) => String(u).startsWith("/api/v1/screen/captions"))).toBe(false);
  });

  it("shows no panel and asks for no position while the mosque has not enabled it", async () => {
    liveScreen(() => following({ surah: 1, ayah: 1, word: 1 }), () => false);
    await tick(3000);
    expect(screen.queryByTestId("quran-panel")).toBeNull();
    expect(videoBox()).toContain("w-full");
    expect(fetchMock.mock.calls.some(([u]) => u === "/api/v1/screen/recitation")).toBe(false);
  });

  it("returns to the full picture at once when the setting is turned off", async () => {
    liveScreen(() => following({ surah: 1, ayah: 1, word: 1 }), (poll) => poll === 1);
    await tick(1000);
    expect(videoBox()).toContain("w-[32%]");
    const video = document.querySelector("video");
    await tick(4500);
    expect(screen.queryByTestId("quran-panel")).toBeNull();
    expect(videoBox()).toContain("w-full");
    expect(document.querySelector("video")).toBe(video);
    expect(playStreamMock).toHaveBeenCalledTimes(1);
  });
});

