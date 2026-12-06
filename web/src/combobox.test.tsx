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
    fireEvent.click(box);
    expect(screen.getAllByRole("option")).toHaveLength(2);
    fireEvent.change(box, { target: { value: "ZAID imam" } });
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual([OPTIONS[1].label]);
    fireEvent.change(box, { target: { value: "nothing like it" } });
    expect(screen.queryAllByRole("option")).toHaveLength(0);
    expect(screen.getByText("Nothing")).toBeTruthy();
  });

  it("picks with the keyboard, then clears the field", () => {
    const { box, onSelect } = setup();
    fireEvent.click(box);
    fireEvent.keyDown(box, { key: "ArrowDown" });
    expect(box.getAttribute("aria-activedescendant")).toBe(screen.getAllByRole("option")[1].id);
    fireEvent.keyDown(box, { key: "Enter" });
    expect(onSelect).toHaveBeenCalledWith("b");
    expect((box as HTMLInputElement).value).toBe("");
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("closes on Escape without picking", () => {
    const { box, onSelect } = setup();
    fireEvent.click(box);
    fireEvent.keyDown(box, { key: "Escape" });
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(onSelect).not.toHaveBeenCalled();
  });

  it("does not open on a plain focus, but on a click, typing or an arrow", () => {
    const { box } = setup();
    fireEvent.focus(box);
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(box.getAttribute("aria-controls")).toBeNull(); // nothing to control while closed
    fireEvent.click(box);
    expect(screen.getByRole("listbox")).toBeTruthy();
    expect(box.getAttribute("aria-controls")).toBe(screen.getByRole("listbox").id);
    fireEvent.blur(box);
    fireEvent.keyDown(box, { key: "ArrowDown" });
    expect(screen.getByRole("listbox")).toBeTruthy();
  });

  it("closes on blur", () => {
    const { box } = setup();
    fireEvent.click(box);
    fireEvent.blur(box);
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(box.getAttribute("aria-expanded")).toBe("false");
  });

  it("picks with a click on an option, without stealing the focus from the field", () => {
    const { box, onSelect } = setup();
    fireEvent.click(box);
    const option = screen.getAllByRole("option")[0];
    expect(fireEvent.mouseDown(option)).toBe(false); // default prevented: the input keeps the focus, no blur
    fireEvent.click(option);
    expect(onSelect).toHaveBeenCalledWith("a");
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("walks with Home and End and scrolls the active option into view", () => {
    const { box } = setup();
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll;
    fireEvent.click(box);
    fireEvent.keyDown(box, { key: "End" });
    expect(box.getAttribute("aria-activedescendant")).toBe(screen.getAllByRole("option")[1].id);
    expect(scroll).toHaveBeenCalledWith({ block: "nearest" });
    fireEvent.keyDown(box, { key: "Home" });
    expect(box.getAttribute("aria-activedescendant")).toBe(screen.getAllByRole("option")[0].id);
  });

  it("announces « no result » in a live region outside the listbox", () => {
    const { box } = setup();
    fireEvent.change(box, { target: { value: "zzz" } });
    expect(screen.queryByRole("listbox")).toBeNull();
    const status = screen.getByRole("status");
    expect(status.getAttribute("aria-live")).toBe("polite");
    expect(status.textContent).toBe("Nothing");
  });

  it("Escape clears the field and closes", () => {
    const { box } = setup();
    fireEvent.change(box, { target: { value: "tafsir" } });
    fireEvent.keyDown(box, { key: "Escape" });
    expect((box as HTMLInputElement).value).toBe("");
    expect(screen.queryByRole("listbox")).toBeNull();
  });
});
