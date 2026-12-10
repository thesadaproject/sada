// @vitest-environment happy-dom

import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fetchRecitationPosition } from "./api";
import {
  RECITATION_IDLE_POLL_MS,
  RECITATION_POLL_MS,
  RECITATION_STALE_MS,
  useRecitationPosition,
} from "./useRecitationPosition";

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

  const tick = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
  const follow = () => renderHook(() => useRecitationPosition("sscr_1.secret", true, true));

  it.each([
    ["not live", { enabled: true, live: false, position: null, age_ms: null }],
    ["disabled", { enabled: false, live: true, position: null, age_ms: null }],
  ])("keeps a slow poll while the server says %s, then follows again", async (_label, data) => {
    fetchPosition.mockResolvedValueOnce({ kind: "ok", data }).mockResolvedValue(active);
    const { result } = follow();
    await tick(0);
    expect(result.current.position).toBeNull();

    await tick(RECITATION_IDLE_POLL_MS - 1);
    expect(fetchPosition).toHaveBeenCalledTimes(1);
    await tick(1);
    expect(fetchPosition).toHaveBeenCalledTimes(2);
    expect(result.current.position).toEqual(active.data.position);

    await tick(RECITATION_POLL_MS);
    expect(fetchPosition).toHaveBeenCalledTimes(3);
  });

  it("drops the position when the server stops answering", async () => {
    fetchPosition.mockResolvedValueOnce(active).mockResolvedValue({ kind: "error" });
    const { result } = follow();
    await tick(0);
    await tick(RECITATION_STALE_MS - active.data.age_ms - 1);
    expect(result.current).toMatchObject({ position: active.data.position, error: true });
    await tick(1);
    expect(result.current).toEqual({ position: null, ageMs: null, error: true });
  });

  it("drops the position when a request never comes back", async () => {
    fetchPosition.mockResolvedValueOnce(active).mockReturnValue(new Promise(() => {}));
    const { result } = follow();
    await tick(0);
    await tick(RECITATION_STALE_MS);
    expect(result.current.position).toBeNull();
  });

  it("counts the age the server announces", async () => {
    const old = { kind: "ok" as const, data: { ...active.data, age_ms: RECITATION_STALE_MS - 400 } };
    fetchPosition.mockResolvedValueOnce(old).mockReturnValue(new Promise(() => {}));
    const { result } = follow();
    await tick(0);
    expect(result.current.position).toEqual(active.data.position);
    await tick(400);
    expect(result.current.position).toBeNull();
  });

  it("does not bring back a position from before a drop", async () => {
    fetchPosition.mockResolvedValueOnce(active).mockReturnValue(new Promise(() => {}));
    const { result, rerender } = renderHook(
      ({ live }: { live: boolean }) => useRecitationPosition("sscr_1.secret", live, true),
      { initialProps: { live: true } },
    );
    await tick(0);
    rerender({ live: false });
    rerender({ live: true });
    expect(result.current.position).toBeNull();
  });

  it("stops and clears on a refused credential", async () => {
    fetchPosition.mockResolvedValueOnce(active).mockResolvedValue({ kind: "unauthorized" });
    const { result } = follow();
    await tick(0);
    await tick(RECITATION_POLL_MS);
    expect(result.current.position).toBeNull();
    await tick(RECITATION_STALE_MS);
    expect(fetchPosition).toHaveBeenCalledTimes(2);
  });
});
