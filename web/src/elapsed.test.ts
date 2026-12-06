import { describe, expect, it } from "vitest";
import { elapsed } from "./elapsed";

describe("elapsed", () => {
  it("reads minutes then hours", () => {
    const ago = (min: number) => new Date(Date.now() - min * 60000).toISOString();
    expect(elapsed(ago(12))).toBe("12 min");
    expect(elapsed(ago(185))).toBe("3 h 05");
    expect(elapsed(null)).toBe("");
    expect(elapsed("nope")).toBe("");
  });
});
