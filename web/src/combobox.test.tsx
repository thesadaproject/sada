// @vitest-environment happy-dom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Combobox } from "@sada/ui";

const OPTIONS = [
  { value: "a", label: "Samedi · Fiqh du jeûne · Imam Abdallah" },
  { value: "b", label: "Mercredi · Tafsir · Imam Zaïd" },
];

function setup() {
  const onSelect = vi.fn();
  render(<Combobox label="Session" emptyText="Nothing" options={OPTIONS} onSelect={onSelect} />);
  return { box: screen.getByRole("combobox", { name: "Session" }), onSelect };
}

describe("Combobox", () => {
  afterEach(cleanup);

  it("filters on every word, ignoring case and accents", () => {
    const { box } = setup();
    fireEvent.focus(box);
    expect(screen.getAllByRole("option")).toHaveLength(2);
    fireEvent.change(box, { target: { value: "ZAID imam" } });
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual([OPTIONS[1].label]);
    fireEvent.change(box, { target: { value: "nothing like it" } });
    expect(screen.queryAllByRole("option")).toHaveLength(0);
    expect(screen.getByText("Nothing")).toBeTruthy();
  });

  it("picks with the keyboard, then clears the field", () => {
    const { box, onSelect } = setup();
    fireEvent.focus(box);
    fireEvent.keyDown(box, { key: "ArrowDown" });
    expect(box.getAttribute("aria-activedescendant")).toBe(screen.getAllByRole("option")[1].id);
    fireEvent.keyDown(box, { key: "Enter" });
    expect(onSelect).toHaveBeenCalledWith("b");
    expect((box as HTMLInputElement).value).toBe("");
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("closes on Escape without picking", () => {
    const { box, onSelect } = setup();
    fireEvent.focus(box);
    fireEvent.keyDown(box, { key: "Escape" });
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(onSelect).not.toHaveBeenCalled();
  });
});
