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
    const radios = screen.getAllByRole("radio") as HTMLInputElement[];
    expect(radios.map((r) => r.checked)).toEqual([false, true]); // « none », then the session itself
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

  it("defaults to no session, and the selector replaces the choice instead of adding to it", async () => {
    api.replays.mockResolvedValue({ items: [FRIDAY_OLD, WEDNESDAY, SATURDAY], total: 3 });
    api.importerVideo.mockReturnValue({ annuler: vi.fn(), promesse: Promise.resolve({ ok: true, message: "", run: "r" }) });
    await monter();
    fireEvent.click(screen.getByRole("tab", { name: /dars.tabs.import/ }));
    await act(async () => { for (let i = 0; i < 6; i++) await Promise.resolve(); });
    // nothing planned on today's date: only « none » is offered, and it is selected
    expect((screen.getByRole("radio", { name: "dars.attachNone" }) as HTMLInputElement).checked).toBe(true);
    expect(screen.getAllByRole("radio")).toHaveLength(1);

    const box = screen.getByRole("combobox", { name: "dars.attachOther" });
    const list = () => within(screen.getByRole("listbox", { name: "dars.attachOther" }));
    fireEvent.focus(box);
    const options = list().getAllByRole("option").map((o) => o.textContent ?? "");
    // every waiting session, newest first, with date, time, type, title and speaker
    expect(options).toHaveLength(3);
    expect(options[0]).toMatch(/10:00 · Dars · Fasting fiqh · Imam Abdallah/);
    expect(options[1]).toMatch(/20:00 · Dars · Tafsir Al-Kahf · Imam Karim/);
    expect(options[2]).toContain("Older tafsir");

    fireEvent.change(box, { target: { value: "karim" } });
    expect(list().getAllByRole("option")).toHaveLength(1);
    fireEvent.click(list().getByRole("option"));
    let radios = screen.getAllByRole("radio") as HTMLInputElement[];
    expect(radios.filter((r) => r.checked)).toHaveLength(1); // one choice: the Wednesday
    expect(radios[1].checked).toBe(true);

    // choosing another one replaces it; the first goes back to the selector
    fireEvent.focus(box);
    expect(list().getAllByRole("option")).toHaveLength(2);
    fireEvent.change(box, { target: { value: "older" } });
    fireEvent.click(list().getByRole("option"));
    radios = screen.getAllByRole("radio") as HTMLInputElement[];
    expect(radios).toHaveLength(2);
    expect(radios[1].checked).toBe(true);
    expect(radios[1].closest("label")?.textContent).toContain("Older tafsir");

    fireEvent.change(screen.getByLabelText("dars.title_"), { target: { value: "Free video" } });
    const file = new File(["x"], "obs.mp4", { type: "video/mp4" });
    fireEvent.change(document.querySelector('input[type="file"]') as HTMLInputElement, { target: { files: [file] } });
    fireEvent.click(screen.getByText("dars.importSubmit"));
    await act(async () => { for (let i = 0; i < 6; i++) await Promise.resolve(); });
    expect(api.importerVideo.mock.calls[0][1].replay).toBe("mer@2026-11-18");
  });

  it("can go back to « none » and sends no session", async () => {
    api.replays.mockResolvedValue({ items: [SATURDAY], total: 1 });
    api.importerVideo.mockReturnValue({ annuler: vi.fn(), promesse: Promise.resolve({ ok: true, message: "", run: "r" }) });
    await monter();
    fireEvent.click(screen.getByRole("tab", { name: /dars.tabs.replays/ }));
    fireEvent.click(screen.getByText("dars.importReplay"));
    await act(async () => { for (let i = 0; i < 6; i++) await Promise.resolve(); });
    fireEvent.click(screen.getByRole("radio", { name: "dars.attachNone" }));
    const file = new File(["x"], "obs.mp4", { type: "video/mp4" });
    fireEvent.change(document.querySelector('input[type="file"]') as HTMLInputElement, { target: { files: [file] } });
    fireEvent.click(screen.getByText("dars.importSubmit"));
    await act(async () => { for (let i = 0; i < 6; i++) await Promise.resolve(); });
    expect(api.importerVideo.mock.calls[0][1].replay).toBe("");
  });
});
