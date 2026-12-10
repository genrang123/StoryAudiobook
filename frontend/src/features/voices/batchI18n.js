import { BATCH_CATALOG } from "../../i18n/catalogs/index.js";

export const BATCH_I18N_CATALOG = BATCH_CATALOG;

const BATCH_CATALOG_KEYS = Object.freeze(Object.keys(BATCH_CATALOG));

export function registerBatchI18n(i18n) {
  if (!i18n || i18n.__studioI18nFallback || typeof i18n.register !== "function") {
    return;
  }
  if (typeof i18n.has === "function") {
    let missing = false;
    for (let i = 0; i < BATCH_CATALOG_KEYS.length; i += 1) {
      if (!i18n.has(BATCH_CATALOG_KEYS[i], "en")) {
        missing = true;
        break;
      }
    }
    if (!missing) {
      return;
    }
  }
  i18n.register(BATCH_CATALOG);
}
