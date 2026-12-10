// @vitest-environment happy-dom
import { act, cleanup, render, renderHook, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import fatiha from "../../public/quran/1.json";
import najm from "../../public/quran/53.json";
import "../i18n";
import QuranFollow from "./QuranFollow";
import type { SurahData } from "./quran";
import { useHeld } from "./useHeld";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const load = async (surah: number): Promise<SurahData> => (surah === 1 ? fatiha : najm);
const panel = () => screen.getByTestId("quran-follow");
const active = () => document.querySelector('[data-state="active"]');
const flush = () => act(async () => {});

describe("QuranFollow", () => {
  it("highlights the recited word and fades out on null, keeping its last frame", async () => {
    const { rerender } = render(<QuranFollow position={{ surah: 53, ayah: 3, word: 2 }} loadSurah={load} />);
    await flush();
    expect(panel().dataset.visible).toBe("true");
    expect(active()?.getAttribute("data-word")).toBe("2");
    expect(screen.getByTestId("quran-ref").textContent).toBe("53:3");

    rerender(<QuranFollow position={null} loadSurah={load} />);
    expect(panel().dataset.visible).toBe("false");
    expect(screen.getByTestId("quran-ref").textContent).toBe("53:3");
  });

  it("stays hidden until there is something to show", () => {
    render(<QuranFollow position={null} loadSurah={load} />);
    expect(panel().dataset.visible).toBe("false");
  });

  it("keeps the previous surah on screen while the next one loads", async () => {
    let deliver: (data: SurahData) => void = () => {};
    const slow = (surah: number) =>
      surah === 1 ? Promise.resolve(fatiha as SurahData) : new Promise<SurahData>((resolve) => (deliver = resolve));
    const { rerender } = render(<QuranFollow position={{ surah: 1, ayah: 7, word: 9 }} loadSurah={slow} />);
    await flush();
    rerender(<QuranFollow position={{ surah: 53, ayah: 1, word: 1 }} loadSurah={slow} />);
    expect(screen.getByTestId("quran-ref").textContent).toBe("1:7");
    expect(panel().dataset.visible).toBe("true");
    await act(async () => deliver(najm));
    expect(screen.getByTestId("quran-ref").textContent).toBe("53:1");
    expect(screen.getByTestId("quran-prev").textContent).toContain("بِسْمِ");
  });

  it("retries a surah that failed to load", async () => {
    vi.useFakeTimers();
    const flaky = vi.fn(load).mockRejectedValueOnce(new Error("offline"));
    render(<QuranFollow position={{ surah: 1, ayah: 1, word: 1 }} loadSurah={flaky} />);
    await flush();
    expect(panel().dataset.visible).toBe("false");
    await act(() => vi.advanceTimersByTimeAsync(3000));
    expect(panel().dataset.visible).toBe("true");
    expect(flaky).toHaveBeenCalledTimes(2);
  });
});

describe("useHeld", () => {
  const held = () =>
    renderHook(({ on, active }) => useHeld(on, active, 90_000), { initialProps: { on: false, active: true } });

  it("holds the split layout through a pause", () => {
    vi.useFakeTimers();
    const { result, rerender } = held();
    expect(result.current).toBe(false);
    rerender({ on: true, active: true });
    rerender({ on: false, active: true });
    act(() => vi.advanceTimersByTime(60_000));
    expect(result.current).toBe(true);
    rerender({ on: true, active: true });
    rerender({ on: false, active: true });
    act(() => vi.advanceTimersByTime(89_000));
    expect(result.current).toBe(true);
    act(() => vi.advanceTimersByTime(2000));
    expect(result.current).toBe(false);
  });

  it("forgets it when the live ends, so the next one starts on the full picture", () => {
    const { result, rerender } = held();
    rerender({ on: true, active: true });
    rerender({ on: false, active: false });
    expect(result.current).toBe(false);
    rerender({ on: false, active: true });
    expect(result.current).toBe(false);
  });
});
