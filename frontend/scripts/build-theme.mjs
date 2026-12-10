#!/usr/bin/env node
/**
 * Compiles Tailwind v3 theme CSS entrypoints in `frontend/src/styles/theme/` into
 * `src/story_audiobook/web/static/` (`styles.css`, `omni-batch.css`,
 * `sakuga-feedback.css`) with Preflight disabled.
 *
 * Usage:
 *   node frontend/scripts/build-theme.mjs          # Build all three theme CSS assets
 *   node frontend/scripts/build-theme.mjs --check  # Fail if on-disk assets differ from compiled output
 */

import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import postcss from "postcss";
import postcssImport from "postcss-import";
import tailwindcss from "tailwindcss";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const FRONTEND_DIR = path.resolve(__dirname, "..");
const REPO_ROOT = path.resolve(FRONTEND_DIR, "..");
const THEME_DIR = path.join(FRONTEND_DIR, "src", "styles", "theme");
const STATIC_DIR = path.join(REPO_ROOT, "src", "story_audiobook", "web", "static");
const TAILWIND_CONFIG = path.join(FRONTEND_DIR, "tailwind.config.cjs");

const require = createRequire(import.meta.url);

const THEME_FILES = [
  "styles.css",
  "omni-batch.css",
  "sakuga-feedback.css",
];

function createProcessor() {
  const baseConfig = require(TAILWIND_CONFIG);
  return postcss([
    postcssImport(),
    tailwindcss({
      ...baseConfig,
      // Theme inputs only expand @apply rules (no @tailwind utilities scan);
      // dummy raw entry prevents Tailwind v3 empty-content warnings.
      content: [{ raw: "", extension: "html" }],
      corePlugins: {
        ...baseConfig.corePlugins,
        preflight: false,
      },
    }),
  ]);
}

function normalizeLf(css) {
  return `${css.replace(/\r\n/g, "\n").trimEnd()}\n`;
}

export async function buildTheme({ check = false } = {}) {
  const processor = createProcessor();

  for (const name of THEME_FILES) {
    const input = path.join(THEME_DIR, name);
    const output = path.join(STATIC_DIR, name);
    const source = fs.readFileSync(input, "utf8");
    const { css } = await processor.process(source, { from: input });
    const compiled = normalizeLf(css);

    if (check) {
      const existing = fs.existsSync(output)
        ? fs.readFileSync(output, "utf8").replace(/\r\n/g, "\n")
        : "";
      if (existing !== compiled) {
        throw new Error(
          `[build-theme] Out-of-date CSS asset: ${path.relative(REPO_ROOT, output)}. Run \`npm run build:css\`.`,
        );
      }
    } else {
      fs.mkdirSync(STATIC_DIR, { recursive: true });
      fs.writeFileSync(output, compiled, "utf8");
    }

    const bytes = Buffer.byteLength(compiled, "utf8");
    const lines = compiled.split("\n").length - 1;
    console.log(
      `[build-theme] ${check ? "verified" : "built"} ${path.relative(REPO_ROOT, output)} (${lines} lines, ${bytes} bytes)`,
    );
  }
}

const isDirectRun =
  Boolean(process.argv[1]) && path.resolve(process.argv[1]) === path.resolve(__filename);

if (isDirectRun) {
  const args = process.argv.slice(2);
  const unknown = args.filter((arg) => arg !== "--check");
  if (unknown.length > 0) {
    console.error(
      `[build-theme] Unsupported argument(s): ${unknown.join(", ")}. Expected optional --check.`,
    );
    process.exitCode = 1;
  } else {
    buildTheme({ check: args.includes("--check") }).catch((err) => {
      console.error(err instanceof Error ? err.message : String(err));
      process.exitCode = 1;
    });
  }
}
