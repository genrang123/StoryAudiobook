// Shared dev/test-only in-memory esbuild helper for compiling React Studio test fixtures.
// Reuses frontend/scripts/build.mjs's exact JSX pipeline without adding
// any test backdoors to /assets/studio-react.js or writing temporary files into static/.

import path from "node:path";
import { fileURLToPath } from "node:url";
import { buildFrontendEntry } from "../../frontend/scripts/build.mjs";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

export const DEFAULT_FIXTURE_ENTRY = path.join(__dirname, "studio_browser_unit_fixture.jsx");

const bundleCache = new Map();

/**
 * Compile a test-only React fixture ES module in memory via esbuild.
 * Cached by (entryPoint, format, define) within the Node process.
 */
export async function buildStudioFixtureModule({
  entryPoint = DEFAULT_FIXTURE_ENTRY,
  format = "esm",
  minify = false,
  sourcemap = false,
  define = { "process.env.NODE_ENV": '"production"' },
  forceRebuild = false,
} = {}) {
  const resolvedEntry = path.resolve(entryPoint);
  const cacheKey = JSON.stringify([resolvedEntry, format, minify, sourcemap, define]);
  if (!forceRebuild && bundleCache.has(cacheKey)) {
    return bundleCache.get(cacheKey);
  }
  const built = await buildFrontendEntry({
    entryPoint: resolvedEntry,
    format,
    minify,
    sourcemap,
    write: false,
    define,
  });
  bundleCache.set(cacheKey, built.code);
  return built.code;
}
