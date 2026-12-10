import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { execFileSync } from "node:child_process";
import { createRequire } from "node:module";
import esbuild from "esbuild";
import { buildTheme } from "./build-theme.mjs";
import { renderStudioDocument } from "../src/app/documentTemplate.mjs";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

export const FRONTEND_DIR = path.resolve(__dirname, "..");
export const REPO_ROOT = path.resolve(FRONTEND_DIR, "..");
export const SRC_DIR = path.join(FRONTEND_DIR, "src");
export const STATIC_DIR = path.join(REPO_ROOT, "src", "story_audiobook", "web", "static");
export const ASSETS_DIR = STATIC_DIR;

export const OUT_JS = path.join(STATIC_DIR, "studio-react.js");
export const OUT_CSS = path.join(STATIC_DIR, "tailwind.css");
export const OUT_HTML = path.join(STATIC_DIR, "index.html");

const ENTRY_JS = path.join(SRC_DIR, "main.jsx");
const SSR_SHELL_ENTRY = path.join(SRC_DIR, "app", "StudioShell.jsx");
const TAILWIND_INPUT = path.join(SRC_DIR, "styles", "tailwind.input.css");
const TAILWIND_CONFIG = path.join(FRONTEND_DIR, "tailwind.config.cjs");

const require = createRequire(import.meta.url);

/**
 * Shared browser esbuild configuration for both the production bundle and
 * independent test-harness entry bundles.
 */
export function getBaseEsbuildOptions(overrides = {}) {
  const extraPlugins = Array.isArray(overrides.plugins) ? overrides.plugins : [];
  const define = {
    "process.env.NODE_ENV": '"production"',
    ...(overrides.define || {}),
  };

  return {
    bundle: true,
    format: "iife",
    platform: "browser",
    target: ["es2022"],
    jsx: "automatic",
    legalComments: "none",
    ...overrides,
    define,
    plugins: [...extraPlugins],
  };
}

/**
 * Build an independent frontend entry point (such as a test harness or isolated
 * React fixture bundle) using the same React JSX pipeline as production without
 * coupling test code into `/assets/studio-react.js`.
 *
 * Accepts either `entryPoint` / `entryPoints` or `stdin` (`{ contents, resolveDir, loader }`).
 * When `outfile` is omitted (or `write: false`), returns the compiled bundle text in memory.
 */
export async function buildFrontendEntry(options = {}) {
  const {
    entryPoint,
    entryPoints,
    stdin,
    outfile,
    write,
    format = "iife",
    globalName,
    minify = false,
    sourcemap = false,
    define,
    plugins,
    external,
    esbuildOptions = {},
  } = options;

  const resolvedEntries =
    Array.isArray(entryPoints) && entryPoints.length > 0
      ? entryPoints.map((p) => (path.isAbsolute(p) ? p : path.resolve(REPO_ROOT, p)))
      : entryPoint
        ? [path.isAbsolute(entryPoint) ? entryPoint : path.resolve(REPO_ROOT, entryPoint)]
        : undefined;

  if (!resolvedEntries && !stdin) {
    throw new Error("buildFrontendEntry requires `entryPoint`, `entryPoints`, or `stdin`.");
  }

  const shouldWrite = write !== undefined ? Boolean(write) : Boolean(outfile);
  const resolvedOutfile = outfile
    ? path.isAbsolute(outfile)
      ? outfile
      : path.resolve(REPO_ROOT, outfile)
    : undefined;

  if (shouldWrite && resolvedOutfile) {
    fs.mkdirSync(path.dirname(resolvedOutfile), { recursive: true });
  }

  const buildConfig = getBaseEsbuildOptions({
    format,
    minify,
    sourcemap,
    write: shouldWrite,
    define,
    plugins,
    ...(external ? { external } : {}),
    ...(globalName ? { globalName } : {}),
    ...(resolvedEntries ? { entryPoints: resolvedEntries } : {}),
    ...(stdin
      ? {
          stdin: {
            resolveDir: FRONTEND_DIR,
            loader: "jsx",
            ...stdin,
          },
        }
      : {}),
    ...(resolvedOutfile ? { outfile: resolvedOutfile } : {}),
    ...esbuildOptions,
  });

  const result = await esbuild.build(buildConfig);
  const code =
    !shouldWrite && result.outputFiles && result.outputFiles.length > 0
      ? result.outputFiles[0].text
      : resolvedOutfile && fs.existsSync(resolvedOutfile)
        ? fs.readFileSync(resolvedOutfile, "utf8")
        : "";

  return {
    outfile: resolvedOutfile || null,
    code,
    result,
  };
}

export const buildTestBundle = buildFrontendEntry;

export async function buildBundle(options = {}) {
  const outfile = options.outfile
    ? path.isAbsolute(options.outfile)
      ? options.outfile
      : path.resolve(REPO_ROOT, options.outfile)
    : OUT_JS;

  fs.mkdirSync(path.dirname(outfile), { recursive: true });

  await esbuild.build(
    getBaseEsbuildOptions({
      entryPoints: [ENTRY_JS],
      minify: options.minify !== undefined ? Boolean(options.minify) : true,
      sourcemap: options.sourcemap !== undefined ? options.sourcemap : false,
      outfile,
    })
  );

  const bytes = fs.statSync(outfile).size;
  console.log(`[frontend] Built ${path.basename(outfile)} (${bytes} bytes)`);
  return { outfile, bytes };
}

export function buildTailwindCss() {
  const tailwindCli = require.resolve("tailwindcss/lib/cli.js");
  execFileSync(
    process.execPath,
    [
      tailwindCli,
      "-c",
      TAILWIND_CONFIG,
      "-i",
      TAILWIND_INPUT,
      "-o",
      OUT_CSS,
      "--minify",
    ],
    {
      cwd: FRONTEND_DIR,
      stdio: "inherit",
    }
  );
  const bytes = fs.statSync(OUT_CSS).size;
  console.log(`[frontend] Built tailwind.css (${bytes} bytes)`);
  return { outfile: OUT_CSS, bytes };
}

export async function buildStaticHtml(options = {}) {
  const outfile = options.outfile
    ? path.isAbsolute(options.outfile)
      ? options.outfile
      : path.resolve(REPO_ROOT, options.outfile)
    : OUT_HTML;

  // Compile StudioShell.jsx in memory with Node CJS output (keeping React external)
  // so SSR uses the exact same JSX component tree as the browser hydration bundle.
  const ssrResult = await esbuild.build({
    entryPoints: [SSR_SHELL_ENTRY],
    bundle: true,
    write: false,
    format: "cjs",
    platform: "node",
    target: ["node22"],
    jsx: "automatic",
    external: ["react", "react-dom", "react-dom/*"],
    define: {
      "process.env.NODE_ENV": '"production"',
    },
  });

  const code = ssrResult.outputFiles[0].text;
  const ssrModule = { exports: {} };
  const ssrRequire = createRequire(SSR_SHELL_ENTRY);
  const evaluate = new Function("require", "module", "exports", code);
  evaluate(ssrRequire, ssrModule, ssrModule.exports);

  const { StudioShell } = ssrModule.exports;
  if (typeof StudioShell !== "function") {
    throw new Error("frontend/src/app/StudioShell.jsx must export StudioShell");
  }

  const React = require("react");
  const { renderToString } = require("react-dom/server");
  const shellHtml = renderToString(React.createElement(StudioShell));
  const fullHtml = renderStudioDocument(shellHtml);

  fs.mkdirSync(path.dirname(outfile), { recursive: true });
  fs.writeFileSync(outfile, fullHtml, "utf8");
  const bytes = fs.statSync(outfile).size;
  console.log(`[frontend] Built ${path.basename(outfile)} via React 19 SSR (${bytes} bytes)`);
  return { outfile, bytes, html: fullHtml };
}

function parseOnlyArg(argv) {
  const flag = argv.find((arg) => arg.startsWith("--only="));
  if (!flag) return null;
  const val = flag.slice("--only=".length).trim().toLowerCase();
  if (val !== "js" && val !== "css" && val !== "html") {
    throw new Error(`Unsupported --only target: ${val}. Expected js, css, or html.`);
  }
  return val;
}

export async function buildAll({ only = null } = {}) {
  fs.mkdirSync(STATIC_DIR, { recursive: true });

  if (!only || only === "css") {
    buildTailwindCss();
    await buildTheme();
  }
  if (!only || only === "js") {
    await buildBundle();
  }
  if (!only || only === "html") {
    await buildStaticHtml();
  }
}

async function main() {
  const only = parseOnlyArg(process.argv.slice(2));
  await buildAll({ only });
}

const isDirectRun =
  Boolean(process.argv[1]) && path.resolve(process.argv[1]) === path.resolve(__filename);

if (isDirectRun) {
  main().catch((err) => {
    console.error("[frontend] Build failed:", err);
    process.exitCode = 1;
  });
}
