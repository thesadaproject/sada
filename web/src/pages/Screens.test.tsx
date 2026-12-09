// @vitest-environment happy-dom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", async (importOriginal) => ({
  ...(await importOriginal<typeof import("react-i18next")>()),
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "fr" } }),
}));
const api = vi.hoisted(() => ({
  screenDevices: vi.fn(),
  screenPair: vi.fn(),
  screenUpdate: vi.fn(),
  screenRevoke: vi.fn(),
}));
vi.mock("../api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api")>()),
  api,
}));

import { ConfirmContext } from "../confirmContext";
import Screens from "./Screens";

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((ok, fail) => { resolve = ok; reject = fail; });
  return { promise, resolve, reject };
}

const receiver = (changes: Partial<{
  id: number; name: string; online: boolean; last_seen: string | null; user_agent: string | null;
  audio: boolean; idle: "prayer_times" | "black"; watching: boolean;
}> = {}) => ({
  id: 1,
  name: "Salle des femmes",
  online: true,
  last_seen: "2026-12-09T12:00:00Z",
  user_agent: "Mozilla/5.0 (Smart TV browser)",
  audio: false,
  idle: "prayer_times" as const,
  created_at: "2026-12-01T10:00:00Z",
  watching: false,
  ...changes,
});

async function monter(receivers = [receiver()]) {
  api.screenDevices.mockResolvedValue({ screens: receivers });
  render(<ConfirmContext value={async () => true}><Screens /></ConfirmContext>);
  await waitFor(() => expect(api.screenDevices).toHaveBeenCalled());
  await screen.findByText(receivers.length ? "Salle des femmes" : "screens.none");
}

describe("Screens", () => {
  beforeEach(() => {
    for (const fn of Object.values(api)) fn.mockReset();
  });
  afterEach(cleanup);

  it("normalizes the pairing code and adds the screen", async () => {
    await monter([]);
    api.screenPair.mockResolvedValue({ screen: receiver() });
    const code = screen.getByLabelText("screens.code");
    fireEvent.change(code, { target: { value: "abcd2345" } });
    fireEvent.change(screen.getByLabelText("screens.name"), { target: { value: "Salle des femmes" } });
    fireEvent.submit(code.closest("form")!);

    await waitFor(() => expect(api.screenPair).toHaveBeenCalledWith("ABCD-2345", "Salle des femmes"));
    expect(await screen.findByText("screens.paired")).toBeTruthy();
  });

  it("shows audio optimistically while its request is pending, then restores server state on failure", async () => {
    await monter();
    const request = deferred<{ screen: ReturnType<typeof receiver> }>();
    api.screenUpdate.mockReturnValueOnce(request.promise);
    const audio = screen.getByRole("checkbox");
    fireEvent.click(audio);
    expect((audio as HTMLInputElement).checked).toBe(true);
    expect(audio.getAttribute("aria-busy")).toBe("true");

    await act(async () => { request.reject(Object.assign(new Error("refusé"), { code: "forbidden" })); });
    await waitFor(() => expect((screen.getByRole("checkbox") as HTMLInputElement).checked).toBe(false));
    expect(screen.getByText("refusé")).toBeTruthy();
  });

  it("toggles audio through the screen update endpoint", async () => {
    await monter();
    api.screenDevices.mockResolvedValue({ screens: [receiver({ audio: true })] });
    api.screenUpdate.mockResolvedValueOnce({ screen: receiver({ audio: true }) });
    fireEvent.click(screen.getByRole("checkbox"));
    await waitFor(() => expect(api.screenUpdate).toHaveBeenCalledWith(1, { audio: true }));
    await waitFor(() => expect((screen.getByRole("checkbox") as HTMLInputElement).checked).toBe(true));
  });

  it("confirms before revoking a screen", async () => {
    await monter();
    api.screenDevices.mockResolvedValue({ screens: [] });
    api.screenRevoke.mockResolvedValueOnce({ revoked: true });
    fireEvent.click(screen.getByText("screens.revoke"));
    await waitFor(() => expect(api.screenRevoke).toHaveBeenCalledWith(1));
    expect(await screen.findByText("screens.revoked")).toBeTruthy();
    expect(screen.queryByText("Salle des femmes")).toBeNull();
  });

  it.each([
    ["unknown_code", 404],
    ["already_used", 409],
    ["name_taken", 409],
    ["expired", 410],
    ["name_required", 422],
    ["rate_limited", 429],
  ])("maps the %s pairing error to a clear message", async (code, status) => {
    await monter([]);
    api.screenPair.mockRejectedValueOnce(Object.assign(new Error("server error"), { code, status }));
    const field = screen.getByLabelText("screens.code");
    fireEvent.change(field, { target: { value: "ABCD-2345" } });
    fireEvent.submit(field.closest("form")!);
    expect(await screen.findByText(`screens.errors.${code === "rate_limited" ? "rate_limited" : code}`)).toBeTruthy();
  });
});
