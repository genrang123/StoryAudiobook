const languageNames = {
  vi: "Tiếng Việt",
  en: "English",
  zh: "简体中文",
  ja: "日本語",
  ko: "한국어",
  fr: "Français",
  de: "Deutsch",
  es: "Español",
  it: "Italiano",
  pt: "Português",
  ru: "Русский",
  hi: "हिन्दी",
  th: "ไทย",
  id: "Bahasa Indonesia",
};
const localizedText = document.querySelectorAll("[data-i18n]");
const localizedLabels = document.querySelectorAll("[data-label]");
const picker = document.querySelector("#page-language");
const metaDescription = document.querySelector('meta[name="description"]');
const vietnamese = {
  title: document.title,
  description: metaDescription.content,
  play: document.querySelector("#play").getAttribute("aria-label"),
  pause: "Tạm dừng bản đọc mẫu Lá thư trong chai",
  audioError: "Không phát được bản mẫu. Hãy thử lại.",
  readingAlt: document.querySelector("#screen-img").alt,
  translationAlt:
    "Nguyên tác tiếng Việt và bản dịch tiếng Anh của chương Lá thư trong chai",
  voicesAlt:
    "Biểu mẫu thêm giọng OmniVoice với các thẻ tiếng Việt, Anh và Pháp",
};
for (const el of localizedText)
  vietnamese[el.dataset.i18n] = el.textContent.trim().replace(/\s+/g, " ");
for (const el of localizedLabels)
  vietnamese[el.dataset.label] = el.getAttribute("aria-label");
window.landingMessages = { vi: vietnamese };
let messages = vietnamese;
let activeView = "reading";
const views = {
  reading: "studio-doc-va-nghe",
  translation: "doi-chieu-ban-dich",
  voices: "giong-omnivoice",
};
const choices = document.querySelectorAll(".choice");
const image = document.querySelector("#screen-img");
for (const button of choices) {
  button.addEventListener("click", () => {
    activeView = button.dataset.view;
    image.src = `images/${views[activeView]}.webp`;
    image.alt = messages[`${activeView}Alt`];
    document.querySelector("#screen-link").href = image.src;
    for (const item of choices) {
      item.classList.toggle("chosen", item === button);
      item.setAttribute("aria-current", String(item === button));
      item.setAttribute("aria-pressed", String(item === button));
    }
  });
}
const audio = document.querySelector("#sample-audio");
const play = document.querySelector("#play");
const wave = document.querySelector(".wave");
// RMS levels from 34 equal intervals of the bundled chapter excerpt.
for (const height of [
  15, 20, 17, 19, 21, 16, 23, 12, 13, 21, 4, 3, 19, 18, 17, 12, 18, 24, 15, 20,
  15, 15, 17, 10, 3, 10, 20, 12, 18, 17, 19, 14, 17, 9,
]) {
  const bar = document.createElement("i");
  bar.style.height = `${height}px`;
  wave.append(bar);
}
function updateAudio() {
  const playing = !audio.paused && !audio.ended;
  play.setAttribute("aria-pressed", String(playing));
  play.setAttribute("aria-label", playing ? messages.pause : messages.play);
  const duration = Number.isFinite(audio.duration) ? audio.duration : 13;
  const timestamp = (seconds) =>
    `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`;
  document.querySelector("#time").textContent =
    `${timestamp(audio.currentTime)} / ${timestamp(duration)}`;
  Array.from(wave.children).forEach((bar, index) =>
    bar.classList.toggle(
      "heard",
      index < (audio.currentTime / duration) * wave.children.length,
    ),
  );
}
play.addEventListener("click", async () => {
  if (!audio.paused) {
    audio.pause();
    return;
  }
  try {
    await audio.play();
    document.querySelector("#player-status").textContent = "";
  } catch {
    document.querySelector("#player-status").classList.remove("sr");
    document.querySelector("#player-status").textContent = messages.audioError;
  }
});
for (const event of ["play", "pause", "ended", "timeupdate", "loadedmetadata"])
  audio.addEventListener(event, updateAudio);

const localeLoads = new Map();
function loadLocale(code) {
  if (window.landingMessages[code])
    return Promise.resolve(window.landingMessages[code]);
  if (!localeLoads.has(code)) {
    const loading = new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = "landing/locales/" + code + ".js";
      script.onload = () => resolve(window.landingMessages[code]);
      script.onerror = reject;
      document.head.append(script);
    }).finally(() => localeLoads.delete(code));
    localeLoads.set(code, loading);
  }
  return localeLoads.get(code);
}
const storageKey = "storyaudiobook.landing.language";
let requestId = 0;
async function setLanguage(code, remember = false) {
  const id = ++requestId;
  try {
    const next = await loadLocale(code);
    if (id !== requestId) return;
    messages = next;
    document.documentElement.lang = code === "zh" ? "zh-Hans" : code;
    document.title = messages.title;
    metaDescription.content = messages.description;
    for (const el of localizedText) el.textContent = messages[el.dataset.i18n];
    for (const el of localizedLabels)
      el.setAttribute("aria-label", messages[el.dataset.label]);
    image.alt = messages[activeView + "Alt"];
    const status = document.querySelector("#player-status");
    if (status.textContent) status.textContent = messages.audioError;
    picker.setAttribute("label", messages.language);
    updateAudio();
    picker.value = code;
    if (remember) {
      try {
        localStorage.setItem(storageKey, code);
      } catch {
        /* Storage can be disabled. */
      }
    }
  } catch {
    if (id === requestId)
      picker.value = document.documentElement.lang.split("-")[0];
  }
}
for (const [code, name] of Object.entries(languageNames)) {
  const option = new Option(name, code);
  option.lang = code;
  picker.append(option);
}
picker.hidden = false;
picker.addEventListener("change", () => setLanguage(picker.value, true));
let saved;
try {
  saved = localStorage.getItem(storageKey);
} catch {
  /* Keep the default language. */
}
setLanguage(Object.hasOwn(languageNames, saved) ? saved : "vi");
