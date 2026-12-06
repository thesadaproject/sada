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
    // a chosen session replaces the metadata form with a read-only summary taken from the planning
    expect(screen.queryByLabelText("dars.title_")).toBeNull();
    const summary = screen.getByLabelText("dars.planned");
    expect(summary.textContent).toContain("Fasting fiqh");
    expect(summary.textContent).toContain("Imam Abdallah");
    expect(summary.textContent).toContain("Fiqh");
    expect(summary.textContent).toContain("10:00");
    expect(screen.queryByDisplayValue("2026-12-05")).toBeNull(); // no date field either
    const radios = screen.getAllByRole("radio") as HTMLInputElement[];
    expect(radios.map((r) => r.checked)).toEqual([false, true]); // « none », then the session itself
    // back to « none »: the free form is back, still holding the planning's values to start from
    fireEvent.click(radios[0]);
    expect(screen.queryByLabelText("dars.planned")).toBeNull();
    expect((screen.getByLabelText("dars.title_") as HTMLInputElement).value).toBe("Fasting fiqh");
    expect((document.querySelector('input[type="date"]') as HTMLInputElement).value).toBe("2026-12-05");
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
    expect(screen.getByLabelText("dars.title_")).toBeTruthy(); // the free form is shown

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
    expect(screen.queryByLabelText("dars.title_")).toBeNull(); // the form gives way to the summary
    expect(screen.getByLabelText("dars.planned").textContent).toContain("Tafsir Al-Kahf");
    expect((document.querySelector('input[type="date"]'))).toBeNull();

    // choosing another one replaces it; the first goes back to the selector
    fireEvent.focus(box);
    expect(list().getAllByRole("option")).toHaveLength(2);
    fireEvent.change(box, { target: { value: "older" } });
    fireEvent.click(list().getByRole("option"));
    radios = screen.getAllByRole("radio") as HTMLInputElement[];
    expect(radios).toHaveLength(2);
    expect(radios[1].checked).toBe(true);
    expect(radios[1].closest("label")?.textContent).toContain("Older tafsir");

    const file = new File(["x"], "obs.mp4", { type: "video/mp4" });
    fireEvent.change(document.querySelector('input[type="file"]') as HTMLInputElement, { target: { files: [file] } });
    fireEvent.click(screen.getByText("dars.importSubmit"));
    await act(async () => { for (let i = 0; i < 6; i++) await Promise.resolve(); });
    const sent = api.importerVideo.mock.calls[0][1];
    expect(sent.replay).toBe("mer@2026-11-18");
    expect(sent).toMatchObject({ title: "Older tafsir", speaker: "Imam Yusuf", date: "2026-11-18" }); // from the planning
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

  it("preselects the only waiting session of the video's date, and nothing when there are several or none", async () => {
    api.replays.mockResolvedValue({ items: [WEDNESDAY, SATURDAY], total: 2 });
    await monter();
    fireEvent.click(screen.getByRole("tab", { name: /dars.tabs.import/ }));
    await act(async () => { for (let i = 0; i < 6; i++) await Promise.resolve(); });
    const setDate = (v: string) => fireEvent.change(document.querySelector('input[type="date"]') as HTMLInputElement, { target: { value: v } });
    const checked = () => (screen.getAllByRole("radio") as HTMLInputElement[]).filter((r) => r.checked).map((r) => r.closest("label")?.textContent);

    expect(checked()).toEqual(["dars.attachNone"]); // today: no session
    setDate("2026-12-05"); // exactly one: preselected, the form gives way to the summary
    await act(async () => { await Promise.resolve(); });
    expect(checked()).toHaveLength(1);
    expect(checked()[0]).toContain("Fasting fiqh");
    expect(screen.getByLabelText("dars.planned")).toBeTruthy();
    expect(screen.queryByLabelText("dars.title_")).toBeNull();
  });

  it("keeps « none » when several waiting sessions share the video's date", async () => {
    const EVENING = { ...SATURDAY, key: "eve@2026-12-05", event: "eve", time: "18:00", title: "Evening class" };
    api.replays.mockResolvedValue({ items: [SATURDAY, EVENING], total: 2 });
    await monter();
    fireEvent.click(screen.getByRole("tab", { name: /dars.tabs.import/ }));
    await act(async () => { for (let i = 0; i < 6; i++) await Promise.resolve(); });
    fireEvent.change(document.querySelector('input[type="date"]') as HTMLInputElement, { target: { value: "2026-12-05" } });
    const checked = (screen.getAllByRole("radio") as HTMLInputElement[]).filter((r) => r.checked);
    expect(checked).toHaveLength(1);
    expect(checked[0].closest("label")?.textContent).toBe("dars.attachNone");
    expect(screen.getByLabelText("dars.title_")).toBeTruthy();
  });
});
