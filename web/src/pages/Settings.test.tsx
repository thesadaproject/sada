// @vitest-environment happy-dom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "fr" } }),
}));
const api = vi.hoisted(() => ({
  settings: vi.fn(),
  apercuEcran: vi.fn(),
  reglagesMosquee: vi.fn(),
  saveRecitationTranslation: vi.fn(),
}));
vi.mock("../api", () => ({ api }));

import Settings from "./Settings";

const screens = Object.fromEntries(
  ["avant", "priere", "entracte", "termine", "janaza", "dars_fin", "khutba", "dars"].map((name) => [
    name,
    {
      eyebrow: { value: "", default: "" },
      title: { value: "", default: "" },
      sub: { value: "", default: "" },
      foot: { value: "", default: "" },
    },
  ]),
);

function settings() {
  return {
    sections: ["mosque", "prayer", "logo", "screens", "live", "processing", "tarawih"],
    mosque: { name: "Mosquée Exemple", timezone: "Europe/Paris" },
    processing: { clips: 3, enabled: true, min: 1, max: 10, effective: 3 },
    tarawih: {
      mode: "audio", offset_min: 20, isha_min: 10, silence_end_min: 6,
      reciters: [], nights: {}, bounds: {},
    },
    quality: {
      height: 720, video_kbps: 2500, fps: 30, heights: [720], default_kbps: { 720: 2500 },
      kbps_range: [1000, 12000], fps_choices: [30],
    },
    recitation_screens: false,
    recitation_translation: "ar_fr",
    targets: [],
    input: { mode: "push", url: "", push_rtmp: "", has_key: false, modes: ["push"] },
    screens,
    guide: {},
    gabarit: { present: false, url: "" },
  };
}

describe("Settings › recitation subtitles", () => {
  beforeEach(() => {
    for (const fn of Object.values(api)) fn.mockReset();
    api.settings.mockResolvedValue(settings());
    api.apercuEcran.mockResolvedValue("blob:preview");
    api.reglagesMosquee.mockResolvedValue({});
    api.saveRecitationTranslation.mockResolvedValue({});
  });
  afterEach(cleanup);

  it("defaults to Arabic and French and saves the Arabic-only choice", async () => {
    render(<Settings />);
    await waitFor(() => expect(api.settings).toHaveBeenCalled());
    fireEvent.click(await screen.findByRole("tab", { name: "settings.tabs.screens" }));

    const select = await screen.findByRole("combobox", { name: "settings.recitationTranslation" });
    expect((select as HTMLSelectElement).value).toBe("ar_fr");
    fireEvent.change(select, { target: { value: "ar" } });
    expect(screen.getByText("settings.recitationTranslationArabic")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "settings.save" }));
    await waitFor(() => expect(api.saveRecitationTranslation).toHaveBeenCalledWith("ar"));
  });
});
