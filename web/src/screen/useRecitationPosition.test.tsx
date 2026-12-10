// @vitest-environment happy-dom

import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fetchRecitationPosition } from "./api";
import { RECITATION_POLL_MS, useRecitationPosition } from "./useRecitationPosition";

vi.mock("./api", () => ({ fetchRecitationPosition: vi.fn() }));
const fetchPosition = vi.mocked(fetchRecitationPosition);

const active = {
  kind: "ok" as const,
  data: {
    enabled: true,
    live: true,
    position: { surah: 53, ayah: 1, word: 4 },
    age_ms: 120,
  },
};

describe("useRecitationPosition", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    fetchPosition.mockReset();
  });
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  it("polls once per second only while live and enabled", async () => {
    fetchPosition.mockResolvedValue(active);
    const { result, rerender } = renderHook(
      ({ live, enabled }: { live: boolean; enabled: boolean }) =>
        useRecitationPosition("sscr_1.secret", live, enabled),
      { initialProps: { live: true, enabled: true } },
    );
    await act(async () => { await Promise.resolve(); });
    expect(result.current.position).toEqual({ surah: 53, ayah: 1, word: 4 });
    expect(fetchPosition).toHaveBeenCalledTimes(1);

    await act(async () => { vi.advanceTimersByTime(RECITATION_POLL_MS - 1); });
    expect(fetchPosition).toHaveBeenCalledTimes(1);
    await act(async () => { vi.advanceTimersByTime(1); await Promise.resolve(); });
    expect(fetchPosition).toHaveBeenCalledTimes(2);

    rerender({ live: false, enabled: true });
    expect(result.current.position).toBeNull();
    await act(async () => { vi.advanceTimersByTime(RECITATION_POLL_MS * 2); });
    expect(fetchPosition).toHaveBeenCalledTimes(2);
  });

  it("backs off after errors", async () => {
    fetchPosition.mockResolvedValueOnce({ kind: "error" }).mockResolvedValue(active);
    renderHook(() => useRecitationPosition("sscr_1.secret", true, true));
    await act(async () => { await Promise.resolve(); });
    expect(fetchPosition).toHaveBeenCalledTimes(1);
    await act(async () => { vi.advanceTimersByTime(1_999); });
    expect(fetchPosition).toHaveBeenCalledTimes(1);
    await act(async () => { vi.advanceTimersByTime(1); await Promise.resolve(); });
    expect(fetchPosition).toHaveBeenCalledTimes(2);
  });
});
