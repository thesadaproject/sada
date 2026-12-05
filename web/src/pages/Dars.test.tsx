// @vitest-environment happy-dom
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const i18n = vi.hoisted(() => ({ t: (k: string) => k, i18n: { language: "fr" } }));
vi.mock("react-i18next", () => ({ useTranslation: () => i18n }));
const api = vi.hoisted(() => ({
  events: vi.fn(), replays: vi.fn(), markNotHeld: vi.fn(), checkReplays: vi.fn(), importerVideo: vi.fn(),
}));
vi.mock("../api", () => ({ api, ApiError: class extends Error { status = 0; } }));
vi.mock("../session", () => ({ currentSession: () => ({ user: { permissions: ["assign"] } }) }));
vi.mock("./Sermons", () => ({ ListeSeances: () => <p>liste</p> }));

import Dars from "./Dars";

const SATURDAY = {
  key: "sam@2026-12-05", event: "sam", day: "2026-12-05", time: "10:00", kind: "dars", kind_label: "Dars",
  title: "Fasting fiqh", speaker: "Imam Abdallah", series: "Fiqh", session: 4,
};

const WEDNESDAY = {
  key: "mer@2026-12-02", event: "mer", day: "2026-12-02", time: "20:00", kind: "dars", kind_label: "Dars",
  title: "Tafsir Al-Kahf", speaker: "Imam Karim", series: "Tafsir", session: 7,
};
const FRIDAY_OLD = { ...WEDNESDAY, key: "mer@2026-11-18", day: "2026-11-18", title: "Older tafsir", speaker: "Imam Yusuf" };

async function monter() {
  render(<MemoryRouter><Dars /></MemoryRouter>);
  await act(async () => { for (let i = 0; i < 6; i++) await Promise.resolve(); });
}

describe("Dars › sessions waiting for their replay", () => {
  beforeEach(() => {
    for (const f of Object.values(api)) f.mockReset();
    api.events.mockResolvedValue({ items: [], total: 0, kinds: {}, weekdays: [], prayers: [], today: "2026-12-06", replays_missing: 1 });
    api.replays.mockImplementation(async (day?: string) => ({
      items: !day || day === SATURDAY.day ? [SATURDAY] : [], total: 1,
    }));
    api.markNotHeld.mockResolvedValue({ ok: true });
  });
  afterEach(cleanup);

  it("pre-fills the import form from the planned session and attaches the video to it", async () => {
    await monter();
    fireEvent.click(screen.getByRole("tab", { name: /dars.tabs.replays/ }));
    expect(screen.getByText("Fasting fiqh")).toBeTruthy();
    fireEvent.click(screen.getByText("dars.importReplay"));
    await act(async () => { for (let i = 0; i < 6; i++) await Promise.resolve(); });
    const champs = screen.getAllByRole("textbox") as HTMLInputElement[];
    expect(champs.map((c) => c.value)).toEqual(expect.arrayContaining(["Fasting fiqh", "Imam Abdallah", "Fiqh"]));
    expect((document.querySelector('input[type="date"]') as HTMLInputElement).value).toBe("2026-12-05");
    expect((screen.getByRole("checkbox") as HTMLInputElement).checked).toBe(true);
  });

  it("marks a session as not held", async () => {
    await monter();
    fireEvent.click(screen.getByRole("tab", { name: /dars.tabs.replays/ }));
    api.replays.mockResolvedValue({ items: [], total: 0 });
    fireEvent.click(screen.getByText("dars.notHeld"));
    await act(async () => { for (let i = 0; i < 6; i++) await Promise.resolve(); });
    expect(api.markNotHeld).toHaveBeenCalledWith("sam", "2026-12-05");
    expect(screen.getByText("dars.replaysEmpty")).toBeTruthy();
  });

  it("attaches the video to a session of another date chosen in the selector", async () => {
    api.replays.mockResolvedValue({ items: [FRIDAY_OLD, WEDNESDAY, SATURDAY], total: 3 });
    api.importerVideo.mockReturnValue({ annuler: vi.fn(), promesse: Promise.resolve({ ok: true, message: "", run: "r" }) });
    await monter();
    fireEvent.click(screen.getByRole("tab", { name: /dars.tabs.replays/ }));
    fireEvent.click(screen.getAllByText("dars.importReplay")[2]); // the API lists oldest first: Saturday 05/12
    await act(async () => { for (let i = 0; i < 6; i++) await Promise.resolve(); });

    const box = screen.getByRole("combobox", { name: "dars.attachOther" });
    fireEvent.focus(box);
    const list = () => within(screen.getByRole("listbox", { name: "dars.attachOther" }));
    const options = list().getAllByRole("option").map((o) => o.textContent ?? "");
    // every other waiting session, newest first, with date, time, type, title and speaker
    expect(options).toHaveLength(2);
    expect(options[0]).toContain("Tafsir Al-Kahf");
    expect(options[0]).toMatch(/20:00 · Dars · Tafsir Al-Kahf · Imam Karim/);
    expect(options[1]).toContain("Older tafsir");

    fireEvent.change(box, { target: { value: "karim" } });
    expect(list().getAllByRole("option")).toHaveLength(1);
    fireEvent.click(list().getByRole("option"));
    const ticked = (screen.getAllByRole("checkbox") as HTMLInputElement[]).filter((c) => c.checked);
    expect(ticked).toHaveLength(2); // the Saturday box of the date + the chosen Wednesday
    fireEvent.focus(box);
    expect(list().getAllByRole("option")).toHaveLength(1); // a chosen session leaves the selector

    const file = new File(["x"], "obs.mp4", { type: "video/mp4" });
    fireEvent.change(document.querySelector('input[type="file"]') as HTMLInputElement, { target: { files: [file] } });
    fireEvent.click(screen.getByText("dars.importSubmit"));
    await act(async () => { for (let i = 0; i < 6; i++) await Promise.resolve(); });
    expect(api.importerVideo.mock.calls[0][1].replays).toBe("sam@2026-12-05,mer@2026-12-02");
  });
});
