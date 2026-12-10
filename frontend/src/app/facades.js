/**
 * Backward-compatible imperative `window.*` public facades for integration tests
 * and external browser consumers.
 *
 * Production modules resolve dependencies exclusively via `services` injected by
 * `createStudioEnvironment()` — never via `window.*` globals. `window.StudioReact`
 * is intentionally NOT exposed here as a production dependency.
 */

function assignTracked(win, records, key, value) {
  if (!win || value === undefined || value === null) return;
  if (!records.has(key)) {
    const hadOwn = Object.prototype.hasOwnProperty.call(win, key);
    records.set(key, {
      hadOwn,
      previous: hadOwn ? win[key] : undefined,
      installed: value,
    });
  } else {
    records.get(key).installed = value;
  }
  win[key] = value;
}

/**
 * Installs a tracked facade registry onto `win` with deterministic restore on
 * `uninstall()`. Only restores keys whose current value still matches what this
 * registry installed.
 */
export function createWindowFacadeManager(win) {
  const installed = new Map();

  function installKey(key, value) {
    assignTracked(win, installed, key, value);
  }

  function installFromEnvironment(env) {
    if (!win || !env) return;
    const services = env.services || {};
    if (services.i18n) {
      installKey("StudioI18n", services.i18n);
    }
    if (services.sakuga) {
      installKey("SakugaFX", services.sakuga);
      installKey("StoryAudiobookSakugaFX", services.sakuga);
    }
    if (services.feedback) {
      installKey("StoryAudiobookFX", services.feedback);
    }
    if (services.reader) {
      installKey("StoryAudiobookReader", services.reader);
    }
    if (services.avatars) {
      installKey("StoryAudiobookAvatars", services.avatars);
    }
    if (services.player) {
      installKey("StoryAudiobookPlayer", services.player);
    }
    if (services.translation) {
      installKey("StoryPhaseTranslation", services.translation);
    }
    if (services.voices) {
      installKey("StoryPhaseVoices", services.voices);
    }
    if (services.batch) {
      installKey("StoryOmniBatch", services.batch);
    }
    const studioFacade = env.session?.actions.getPublicStudioApi();
    if (studioFacade) {
      installKey("StoryAudiobookStudio", studioFacade);
      if (typeof studioFacade.isPhaseAutoEnabled === "function") {
        installKey("isPhaseAutoEnabled", studioFacade.isPhaseAutoEnabled);
      }
    }
  }

  function uninstall() {
    if (!win) {
      installed.clear();
      return;
    }
    for (const [key, record] of installed.entries()) {
      if (win[key] !== record.installed) continue;
      if (record.hadOwn) {
        win[key] = record.previous;
      } else {
        try {
          delete win[key];
        } catch (_err) {
          win[key] = undefined;
        }
      }
    }
    installed.clear();
  }

  return {
    installKey,
    installFromEnvironment,
    uninstall,
  };
}
