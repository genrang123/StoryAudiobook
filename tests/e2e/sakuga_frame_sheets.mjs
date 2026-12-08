#!/usr/bin/env node
// Captures 9 Sakuga component frame sheets via .agents/skills/sakuga-vfx/look.mjs
// against StoryAudiobook's real loopback HTTP server (/assets/components/demo.html?case=...).

import { spawn, spawnSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, "..", "..");
const LOOK_MJS = join(REPO_ROOT, ".agents", "skills", "sakuga-vfx", "look.mjs");

const argv = process.argv.slice(2);
function getOpt(name, fallback = "") {
  const idx = argv.indexOf(`--${name}`);
  return idx >= 0 && idx + 1 < argv.length ? argv[idx + 1] : fallback;
}

function resolveBrowser() {
  const explicit = getOpt("chrome", "") || process.env.CHROME_BIN || process.env.CHROME || "";
  if (explicit && existsSync(explicit)) return explicit;
  const candidates = [
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
    "C:/Program Files/Microsoft/Edge/Application/msedge.exe",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
  ];
  const found = candidates.find((p) => existsSync(p));
  if (!found) throw new Error("Chrome or Edge not found. Pass --chrome or set CHROME_BIN.");
  return found;
}

function resolvePython() {
  const explicit = getOpt("python", "");
  if (explicit && existsSync(explicit)) return explicit;
  const venvPy = join(REPO_ROOT, ".venv", "Scripts", "python.exe");
  if (existsSync(venvPy)) return venvPy;
  return "python";
}

async function startTempServer(pythonBin) {
  const tempLib = mkdtempSync(join(tmpdir(), "sakuga-sheets-lib-"));
  const pyCode = [
    "import sys, time",
    "from pathlib import Path",
    "from story_audiobook.web import create_server",
    "srv = create_server(library_dir=Path(sys.argv[1]), port=0)",
    "print(srv.url, flush=True)",
    "try:",
    "  srv.serve_forever()",
    "except KeyboardInterrupt:",
    "  pass",
    "finally:",
    "  srv.server_close()",
  ].join("\n");

  const proc = spawn(pythonBin, ["-c", pyCode, tempLib], {
    cwd: REPO_ROOT,
    stdio: ["ignore", "pipe", "pipe"],
  });

  const url = await new Promise((resolveUrl, rejectUrl) => {
    let stdout = "";
    let stderr = "";
    const timer = setTimeout(() => {
      rejectUrl(new Error(`Timed out starting temp web server. stderr=${stderr}`));
    }, 15000);
    proc.stdout.on("data", (chunk) => {
      stdout += String(chunk);
      const line = stdout.split(/\r?\n/).find((l) => l.startsWith("http://127.0.0.1:"));
      if (line) {
        clearTimeout(timer);
        resolveUrl(line.trim());
      }
    });
    proc.stderr.on("data", (chunk) => {
      stderr += String(chunk);
    });
    proc.on("exit", (code) => {
      clearTimeout(timer);
      rejectUrl(new Error(`Temp web server exited early (${code}): ${stderr}`));
    });
  });

  return {
    url,
    close() {
      try {
        proc.kill();
      } catch {
        // Ignore
      }
      try {
        rmSync(tempLib, { recursive: true, force: true });
      } catch {
        // Ignore
      }
    },
  };
}

const CASES = [
  {
    name: "button",
    pad: 120,
    acts: [
      "0.04:document.querySelector('#case-button button').dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,composed:true}))",
      "0.14:(()=>{const b=document.querySelector('#case-button button');b.dispatchEvent(new PointerEvent('pointerup',{bubbles:true,composed:true}));b.click();})()",
    ],
  },
  {
    name: "select",
    pad: 100,
    acts: [
      "0.04:document.querySelector('#case-select').shadowRoot.querySelector('.sel-wrap').dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,composed:true}))",
      "0.14:(()=>{const w=document.querySelector('#case-select').shadowRoot.querySelector('.sel-wrap');const s=document.querySelector('#case-select').shadowRoot.querySelector('select');w.dispatchEvent(new PointerEvent('pointerup',{bubbles:true,composed:true}));s.value='heroine';s.dispatchEvent(new Event('change',{bubbles:true}));})()",
    ],
  },
  {
    name: "toggle",
    pad: 100,
    acts: [
      "0.04:document.querySelector('#case-toggle').shadowRoot.querySelector('input').dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,composed:true}))",
      "0.14:(()=>{const i=document.querySelector('#case-toggle').shadowRoot.querySelector('input');i.dispatchEvent(new PointerEvent('pointerup',{bubbles:true,composed:true}));i.click();})()",
    ],
  },
  {
    name: "checkbox",
    pad: 100,
    acts: [
      "0.04:document.querySelector('#case-checkbox').shadowRoot.querySelector('input').dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,composed:true}))",
      "0.14:(()=>{const i=document.querySelector('#case-checkbox').shadowRoot.querySelector('input');i.dispatchEvent(new PointerEvent('pointerup',{bubbles:true,composed:true}));i.click();})()",
    ],
  },
  {
    name: "slider",
    pad: 120,
    acts: [
      "0.04:(()=>{const r=document.querySelector('#case-slider').shadowRoot.querySelector('input');r.value='55';r.dispatchEvent(new Event('input',{bubbles:true}));})()",
      "0.14:(()=>{const r=document.querySelector('#case-slider').shadowRoot.querySelector('input');r.value='92';r.dispatchEvent(new Event('input',{bubbles:true}));r.dispatchEvent(new Event('change',{bubbles:true}));})()",
    ],
  },
  {
    name: "progress",
    pad: 100,
    acts: [
      "0.14:window.__advanceCaseProgress()",
    ],
  },
  {
    name: "input",
    pad: 100,
    acts: [
      "0.04:(()=>{const i=document.querySelector('#case-input').shadowRoot.querySelector('input');i.focus();i.value='gpt-4o';i.dispatchEvent(new Event('input',{bubbles:true}));})()",
      "0.14:(()=>{const i=document.querySelector('#case-input').shadowRoot.querySelector('input');i.value='gpt-4o-mini';i.dispatchEvent(new Event('input',{bubbles:true}));})()",
    ],
  },
  {
    name: "toast",
    pad: 100,
    acts: [
      "0.14:window.__showCaseToast()",
    ],
  },
  {
    name: "tabs",
    pad: 100,
    acts: [
      "0.04:document.querySelector('#case-tabs [data-tab=\"tts\"]').focus()",
      "0.14:document.querySelector('#case-tabs [data-tab=\"tts\"]').click()",
    ],
  },
];

async function main() {
  if (!existsSync(LOOK_MJS)) {
    throw new Error(`look.mjs not found at ${LOOK_MJS}`);
  }
  const chromeBin = resolveBrowser();
  const outDir = resolve(
    getOpt("out-dir", "") ||
      process.env.STORY_SAKUGA_SHEET_DIR ||
      mkdtempSync(join(tmpdir(), "story-sakuga-sheets-")),
  );
  mkdirSync(outDir, { recursive: true });

  const explicitBaseUrl = getOpt("base-url", "").replace(/\/+$/, "");
  const serverHandle = explicitBaseUrl ? null : await startTempServer(resolvePython());
  const baseUrl = explicitBaseUrl || serverHandle.url;
  const times = "0,0.08,0.16,0.25,0.45,0.9,1.4";
  const outputs = [];

  try {
    for (const item of CASES) {
      const outPath = join(outDir, `${item.name}.png`);
      const url = `${baseUrl}/assets/components/demo.html?case=${encodeURIComponent(item.name)}`;
      const args = [
        LOOK_MJS,
        url,
        "--select",
        "#stage",
        "--pad",
        String(item.pad),
        "--times",
        times,
        "--cols",
        "4",
        "--width",
        "1000",
        "--height",
        "760",
        "--out",
        outPath,
      ];
      for (const act of item.acts) {
        args.push("--act", act);
      }

      const res = spawnSync(process.execPath, args, {
        cwd: REPO_ROOT,
        env: { ...process.env, CHROME: chromeBin },
        encoding: "utf8",
        timeout: 60000,
      });
      if (res.status !== 0 || !existsSync(outPath)) {
        throw new Error(
          `look.mjs failed for case=${item.name} (status=${res.status}):\nSTDOUT:\n${res.stdout}\nSTDERR:\n${res.stderr}`,
        );
      }
      outputs.push(outPath);
      console.log(`[sheet] ${item.name} -> ${outPath}`);
    }
    console.log(`SHEETS_OK (${outputs.length} sheets in ${outDir})`);
  } finally {
    if (serverHandle) serverHandle.close();
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
