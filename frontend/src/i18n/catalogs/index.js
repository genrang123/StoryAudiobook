import shellCatalogData from "./shell.json";
import workspaceCatalogData from "./workspace.json";
import settingsCatalogData from "./settings.json";
import readerCatalogData from "./reader.json";
import batchCatalogData from "./batch.json";

function freezeCatalog(raw) {
  const out = {};
  if (raw && typeof raw === "object") {
    for (const [key, value] of Object.entries(raw)) {
      if (typeof value === "string") {
        out[key] = value;
      } else if (value && typeof value === "object" && !Array.isArray(value)) {
        out[key] = Object.freeze({ ...value });
      }
    }
  }
  return Object.freeze(out);
}

export const SHELL_CATALOG = freezeCatalog(shellCatalogData);
export const WORKSPACE_CATALOG = freezeCatalog(workspaceCatalogData);
export const SETTINGS_CATALOG = freezeCatalog(settingsCatalogData);
export const READER_CATALOG = freezeCatalog(readerCatalogData);
export const BATCH_CATALOG = freezeCatalog(batchCatalogData);

export const CATALOG_NAMES = Object.freeze([
  "shell",
  "workspace",
  "settings",
  "reader",
  "batch",
]);

export const DEFAULT_CATALOG_NAMES = CATALOG_NAMES;

export const CATALOGS = Object.freeze({
  shell: SHELL_CATALOG,
  workspace: WORKSPACE_CATALOG,
  settings: SETTINGS_CATALOG,
  reader: READER_CATALOG,
  batch: BATCH_CATALOG,
});

export function getCatalog(name) {
  if (typeof name !== "string") return null;
  const key = name.trim().toLowerCase();
  return Object.prototype.hasOwnProperty.call(CATALOGS, key) ? CATALOGS[key] : null;
}

export function resolveCatalogSpecs(spec) {
  if (spec === undefined) {
    return DEFAULT_CATALOG_NAMES.map((name) => ({
      name,
      locale: "en",
      entries: CATALOGS[name],
      override: false,
    }));
  }
  if (spec === null || spec === false) {
    return [];
  }
  if (typeof spec === "string") {
    const entries = getCatalog(spec);
    return entries ? [{ name: spec, locale: "en", entries, override: false }] : [];
  }
  if (Array.isArray(spec)) {
    const resolved = [];
    for (const item of spec) {
      if (typeof item === "string") {
        const entries = getCatalog(item);
        if (entries) {
          resolved.push({ name: item, locale: "en", entries, override: false });
        }
      } else if (item && typeof item === "object" && !Array.isArray(item)) {
        if (item.entries && typeof item.entries === "object") {
          resolved.push({
            name: typeof item.name === "string" ? item.name : null,
            locale: typeof item.locale === "string" ? item.locale : "en",
            entries: item.entries,
            override: Boolean(item.override),
          });
        } else {
          resolved.push({ name: null, locale: "en", entries: item, override: false });
        }
      }
    }
    return resolved;
  }
  if (typeof spec === "object") {
    return [{ name: null, locale: "en", entries: spec, override: false }];
  }
  return [];
}
