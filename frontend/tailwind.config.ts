import type { Config } from "tailwindcss";
import { COLOR_TOKENS } from "./src/theme/tokens";

// Every colour token is a Tailwind colour (`bg-surface`, `text-accent`,
// `border-border/60`) read from the active theme's variable in styles.css.
const tokenColors = Object.fromEntries(
  COLOR_TOKENS.map((name) => [name, `hsl(var(--color-${name}) / <alpha-value>)`]),
);

export default {
  darkMode: ["class"],
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    // The tokens replace Tailwind's palette, so `text-white` or
    // `bg-gray-800` compiles to nothing; only the CSS keywords stay.
    colors: {
      transparent: "transparent",
      current: "currentColor",
      inherit: "inherit",
      ...tokenColors,
    },
    extend: {
      // A border with no colour class (preflight's default) is the border token.
      borderColor: { DEFAULT: tokenColors.border },
      borderRadius: {
        DEFAULT: "var(--radius)",
        sm: "var(--radius-sm)",
      },
      fontFamily: {
        sans: "var(--font-ui)",
        prose: "var(--font-prose)",
        mono: "var(--font-mono)",
      },
      animation: {
        "pulse-blue": "pulse-blue 2s ease-in-out infinite",
        "slide-in": "slide-in 0.2s ease-out",
        "fade-in": "fade-in 0.15s ease-out",
        "scale-in": "scale-in 0.15s ease-out",
      },
    },
  },
  plugins: [],
} satisfies Config;
