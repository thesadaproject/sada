// @vitest-environment happy-dom
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const i18n = vi.hoisted(() => ({ t: (k: string) => k, i18n: { language: "fr" } }));
vi.mock("react-i18next", () => ({ useTranslation: () => i18n }));
const api = vi.hoisted(() => ({
  events: vi.fn(), replays: vi.fn(), seanceNonTenue: vi.fn(), verifierReplays: vi.fn(),
}));
vi.mock("../api", () => ({ api, ApiError: class extends Error { status = 0; } }));
vi.mock("../session", () => ({ currentSession: () => ({ user: { permissions: ["assign"] } }) }));
vi.mock("./Sermons", () => ({ ListeSeances: () => <p>liste</p> }));

import Dars from "./Dars";

const SAMEDI = {
  key: "sam@2026-12-05", event: "sam", day: "2026-12-05", time: "10:00", kind: "dars", kind_label: "Dars",
  title: "Fiqh du jeûne", speaker: "Imam Abdallah", series: "Fiqh", session: 4,
};

async function monter() {
  render(<MemoryRouter><Dars /></MemoryRouter>);
  await act(async () => { for (let i = 0; i < 6; i++) await Promise.resolve(); });
}

describe("Dars › sessions waiting for their replay", () => {
  beforeEach(() => {
    for (const f of Object.values(api)) f.mockReset();
    api.events.mockResolvedValue({ items: [], total: 0, kinds: {}, weekdays: [], prayers: [], today: "2026-12-06", replays_missing: 1 });
    api.replays.mockImplementation(async (jour?: string) => ({
      items: !jour || jour === SAMEDI.day ? [SAMEDI] : [], total: 1,
    }));
    api.seanceNonTenue.mockResolvedValue({ ok: true });
  });
  afterEach(cleanup);

  it("pre-fills the import form from the planned session and attaches the video to it", async () => {
    await monter();
    fireEvent.click(screen.getByRole("tab", { name: /dars.tabs.replays/ }));
    expect(screen.getByText("Fiqh du jeûne")).toBeTruthy();
    fireEvent.click(screen.getByText("dars.importReplay"));
    await act(async () => { for (let i = 0; i < 6; i++) await Promise.resolve(); });
    const champs = screen.getAllByRole("textbox") as HTMLInputElement[];
    expect(champs.map((c) => c.value)).toEqual(expect.arrayContaining(["Fiqh du jeûne", "Imam Abdallah", "Fiqh"]));
    expect((document.querySelector('input[type="date"]') as HTMLInputElement).value).toBe("2026-12-05");
    expect((screen.getByRole("checkbox") as HTMLInputElement).checked).toBe(true);
  });

  it("marks a session as not held", async () => {
    await monter();
    fireEvent.click(screen.getByRole("tab", { name: /dars.tabs.replays/ }));
    api.replays.mockResolvedValue({ items: [], total: 0 });
    fireEvent.click(screen.getByText("dars.notHeld"));
    await act(async () => { for (let i = 0; i < 6; i++) await Promise.resolve(); });
    expect(api.seanceNonTenue).toHaveBeenCalledWith("sam", "2026-12-05");
    expect(screen.getByText("dars.replaysEmpty")).toBeTruthy();
  });
});
