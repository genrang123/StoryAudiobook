const path = require("node:path");

const srcContentGlob = path.join(__dirname, "src", "**", "*.{js,jsx}").replace(/\\/g, "/");

/** @type {import('tailwindcss').Config} */
module.exports = {
  content: [srcContentGlob],
  corePlugins: {
    preflight: false,
  },
  theme: {
    extend: {
      colors: {
        studio: {
          rail: "var(--studio-rail)",
          "rail-ink": "var(--studio-rail-ink)",
          "rail-muted": "var(--studio-rail-muted)",
          primary: "var(--studio-primary)",
          "primary-hover": "var(--studio-primary-hover)",
          "primary-soft": "var(--studio-primary-soft)",
          bg: "var(--studio-bg)",
          surface: "var(--studio-surface)",
          divider: "var(--studio-divider)",
          border: "var(--studio-border)",
          "border-strong": "var(--studio-border-strong)",
          ink: "var(--studio-ink)",
          "ink-secondary": "var(--studio-ink-secondary)",
          muted: "var(--studio-muted)",
          "active-bg": "var(--studio-active-bg)",
          "active-ink": "var(--studio-active-ink)",
          "warning-bg": "var(--studio-warning-bg)",
          "warning-border": "var(--studio-warning-border)",
          "warning-ink": "var(--studio-warning-ink)",
          danger: "var(--studio-danger)",
          "danger-bg": "var(--studio-danger-bg)",
          "danger-border": "var(--studio-danger-border)",
        },
      },
      fontFamily: {
        studio: ["var(--font-ui)"],
        "studio-mono": ["var(--font-mono)"],
      },
    },
  },
  plugins: [],
};
