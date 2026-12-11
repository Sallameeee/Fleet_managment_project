import type { Config } from "tailwindcss";

// Theming strategy: the `ink` (surfaces), `slate` (text), `white` (strong text),
// and `brand.sage` colors are driven by CSS variables that flip between dark
// (default, :root) and light (html.light) in globals.css. This themes every
// existing class (bg-ink-*, text-slate-*, text-white, text-brand-sage) without
// editing component markup. brand DEFAULT/primary stay fixed so buttons keep
// the brand green in both modes.
const v = (name: string) => `rgb(var(${name}) / <alpha-value>)`;

const config: Config = {
  darkMode: "class",
  content: ["./app/**/*.{ts,tsx}", "./views/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}", "./classic/**/*.{ts,tsx}", "./lib/**/*.tsx"],
  theme: {
    extend: {
      fontFamily: {
        sans: ["var(--font-ui)", "ui-sans-serif", "system-ui", "sans-serif"],
        mono: ["var(--font-code)", "ui-monospace", "monospace"],
      },
      colors: {
        white: "rgb(var(--c-strong) / <alpha-value>)",
        "white-fixed": "#ffffff", // white that stays white in light mode
        brand: {
          DEFAULT: "#3AA76D", // primary green (fixed)
          primary: "#3AA76D",
          sage: "rgb(var(--c-brand-sage) / <alpha-value>)", // readable accent in both modes
          dark: "#2c8255",
        },
        ink: {
          950: "rgb(var(--c-ink-950) / <alpha-value>)",
          900: "rgb(var(--c-ink-900) / <alpha-value>)",
          850: "rgb(var(--c-ink-850) / <alpha-value>)",
          800: "rgb(var(--c-ink-800) / <alpha-value>)",
          700: "rgb(var(--c-ink-700) / <alpha-value>)",
        },
        slate: {
          100: "rgb(var(--c-slate-100) / <alpha-value>)",
          200: "rgb(var(--c-slate-200) / <alpha-value>)",
          300: "rgb(var(--c-slate-300) / <alpha-value>)",
          400: "rgb(var(--c-slate-400) / <alpha-value>)",
          500: "rgb(var(--c-slate-500) / <alpha-value>)",
        },
        // Status hues the inherited markup uses: Tailwind's own values in the
        // classic design, the new status scale in the new one (styles/v3.css).
        red: { 100: v("--red-100"), 200: v("--red-200"), 300: v("--red-300"), 400: v("--red-400"), 500: v("--red-500"), 600: v("--red-600") },
        amber: { 100: v("--amber-100"), 200: v("--amber-200"), 300: v("--amber-300"), 400: v("--amber-400"), 500: v("--amber-500"), 600: v("--amber-600") },
        emerald: { 200: v("--emerald-200"), 300: v("--emerald-300"), 400: v("--emerald-400"), 500: v("--emerald-500") },
        sky: { 200: v("--sky-200"), 300: v("--sky-300"), 400: v("--sky-400"), 500: v("--sky-500") },
        // The new design system: say what a colour MEANS, never which hue it is.
        canvas: v("--canvas"),
        surface: v("--surface"),
        sunken: v("--sunken"),
        raised: v("--raised"),
        hover: v("--hover"),
        line: v("--line"),
        "line-strong": v("--line-strong"),
        fg: v("--fg"),
        body: v("--body"),
        muted: v("--muted"),
        faint: v("--faint"),
        accent: v("--accent"),
        "accent-solid": v("--accent-solid"),
        "on-accent": v("--on-accent"),
        "accent-soft": v("--accent-soft"),
        "accent-line": v("--accent-line"),
        done: v("--done"),
        bad: v("--bad"),
        "bad-solid": v("--bad-solid"),
        "bad-soft": v("--bad-soft"),
        "bad-line": v("--bad-line"),
        warn: v("--warn"),
        "warn-solid": v("--warn-solid"),
        "warn-soft": v("--warn-soft"),
        "warn-line": v("--warn-line"),
        info: v("--info"),
        "info-solid": v("--info-solid"),
        "info-soft": v("--info-soft"),
        "info-line": v("--info-line"),
        rail: v("--rail"),
        "rail-fg": v("--rail-fg"),
        "rail-muted": v("--rail-muted"),
        "rail-hover": v("--rail-hover"),
        "rail-active": v("--rail-active"),
        "rail-line": v("--rail-line"),
      },
    },
  },
  plugins: [],
};

export default config;
