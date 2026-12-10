/**
 * Exact HTML5 document shell wrapping the React 19 SSR output of <StudioShell />.
 * Preserves static head metadata, CSRF placeholder, strict CSP (zero inline scripts/styles,
 * zero external CDNs), stylesheet order, and a single locally built React entry bundle
 * loaded in <head> for flicker-free VI/EN first paint and single-root hydration.
 */

export const SHELL_ROOT_ID = "studio-app-root";
export const STUDIO_APP_ATTR = "data-studio-app";
export const ENTRY_SCRIPT_SRC = "/assets/studio-react.js";

export const STYLESHEET_HREFS = Object.freeze([
  "/assets/fonts.css",
  "/assets/components/sakuga-tokens.css",
  "/assets/styles.css",
  "/assets/omni-batch.css",
  "/assets/sakuga-feedback.css",
  "/assets/tailwind.css",
]);

export function renderStudioDocument(shellHtml) {
  const stylesheetLinks = STYLESHEET_HREFS.map(
    (href) => `  <link rel="stylesheet" href="${href}">`
  ).join("\n");

  return [
    "<!doctype html>",
    '<html lang="vi">',
    "<head>",
    '  <meta charset="utf-8">',
    '  <meta name="viewport" content="width=device-width, initial-scale=1">',
    '  <meta name="csrf-token" content="{{CSRF_TOKEN}}">',
    '  <title data-i18n>StoryAudiobook — Studio cục bộ</title>',
    '  <link rel="icon" href="/assets/favicon.svg" type="image/svg+xml">',
    '  <link rel="preload" href="/assets/fonts/nunito-wght-normal.woff2" as="font" type="font/woff2" crossorigin>',
    stylesheetLinks,
    `  <script src="${ENTRY_SCRIPT_SRC}"></script>`,
    "</head>",
    "<body>",
    `  <div id="${SHELL_ROOT_ID}" ${STUDIO_APP_ATTR}="studio">${shellHtml}</div>`,
    "</body>",
    "</html>",
    "",
  ].join("\n");
}
