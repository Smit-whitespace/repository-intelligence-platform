const HSL_TRIPLET = /^(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)%\s+(\d+(?:\.\d+)?)%$/;

/**
 * A colour token's value, a bare HSL triplet such as `220 14% 10%`, as
 * `#rrggbb`: for APIs that take a colour string rather than CSS (Monaco's
 * themes). Null when the value is not such a triplet.
 */
export function tripletToHex(triplet: string): string | null {
  const match = HSL_TRIPLET.exec(triplet.trim());
  if (!match) {
    return null;
  }
  const hue = Number(match[1]) % 360;
  const saturation = Number(match[2]) / 100;
  const lightness = Number(match[3]) / 100;

  // CSS Color 4's HSL to RGB conversion.
  const amount = saturation * Math.min(lightness, 1 - lightness);
  const channel = (n: number) => {
    const k = (n + hue / 30) % 12;
    return lightness - amount * Math.max(-1, Math.min(k - 3, 9 - k, 1));
  };
  const hex = [channel(0), channel(8), channel(4)]
    .map((value) => Math.round(value * 255).toString(16).padStart(2, "0"))
    .join("");
  return `#${hex}`;
}
