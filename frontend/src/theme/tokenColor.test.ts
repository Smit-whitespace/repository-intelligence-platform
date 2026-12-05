import { describe, expect, it } from "vitest";
import { tripletToHex } from "./tokenColor";

describe("tripletToHex", () => {
  it.each([
    ["0 0% 100%", "#ffffff"],
    ["0 0% 0%", "#000000"],
    ["0 100% 50%", "#ff0000"],
    ["120 100% 25%", "#008000"],
    ["240 100% 50%", "#0000ff"],
    ["40 28% 90%", "#ede8de"],
    [" 220 14% 10% ", "#16181d"],
  ])("turns %j into %s", (triplet, hex) => {
    expect(tripletToHex(triplet)).toBe(hex);
  });

  it.each(["", "red", "220 14 10", "hsl(220 14% 10%)"])("rejects %j", (value) => {
    expect(tripletToHex(value)).toBeNull();
  });
});
