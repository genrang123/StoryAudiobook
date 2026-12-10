import React from "react";
import { SYSTEM_ROLE_LABELS } from "./i18n.js";

const SVG_NS = "http://www.w3.org/2000/svg";

const MALE_PALETTES = [
  { bg: "#F4ECE4", ring: "#E5D6C7", hair: "#7A4B36", coat: "#8B3A42", accent: "#2B3A67", skin: "#FCE5D2", shade: "#EECBB2" },
  { bg: "#E6EEFA", ring: "#CFDDF2", hair: "#2C364D", coat: "#334155", accent: "#4F46E5", skin: "#FDE6D4", shade: "#EDCBB2" },
  { bg: "#F7E9E6", ring: "#EBD3CE", hair: "#B2463A", coat: "#7F2F37", accent: "#1F2937", skin: "#FBE0CB", shade: "#E9C3A6" },
  { bg: "#F6F0DF", ring: "#E7DBBC", hair: "#B8935A", coat: "#3B4A6B", accent: "#7C3AED", skin: "#FDE8D6", shade: "#EFCEB5" },
  { bg: "#E6F3EE", ring: "#CCE6DC", hair: "#3B5254", coat: "#2C4251", accent: "#2563EB", skin: "#FCE5D2", shade: "#ECC9AE" },
  { bg: "#EFEAF8", ring: "#DCD3F0", hair: "#54426B", coat: "#3C3658", accent: "#6D28D9", skin: "#FDE7D6", shade: "#EDCBB2" },
  { bg: "#F5EEE6", ring: "#E4D7C8", hair: "#9C6B43", coat: "#4B5563", accent: "#0F766E", skin: "#FCE4D0", shade: "#EBC7AB" },
  { bg: "#E8F1F8", ring: "#D0E2F0", hair: "#475569", coat: "#1E3A5F", accent: "#4F46E5", skin: "#FDE6D4", shade: "#EDCBB2" },
];

const FEMALE_PALETTES = [
  { bg: "#ECEBF8", ring: "#D9D6EF", hair: "#2A2438", coat: "#7C2D3E", accent: "#2563EB", skin: "#FFF0E4", shade: "#F2D5C0" },
  { bg: "#FCF0E2", ring: "#F2DAC0", hair: "#D49B6A", coat: "#8C3B4A", accent: "#4F46E5", skin: "#FFF0E4", shade: "#F3D4BC" },
  { bg: "#FCEAF0", ring: "#F6D1DF", hair: "#E598AC", coat: "#7E3548", accent: "#6D28D9", skin: "#FFF2E8", shade: "#F4D6C4" },
  { bg: "#F4ECE6", ring: "#E4D5CA", hair: "#6B4235", coat: "#374151", accent: "#9333EA", skin: "#FDE8D7", shade: "#EDCBB2" },
  { bg: "#EBF4FA", ring: "#D2E5F2", hair: "#4A5A82", coat: "#3B4D6B", accent: "#DB2777", skin: "#FFF0E4", shade: "#F1D3BE" },
  { bg: "#F6F1E0", ring: "#E9DFBE", hair: "#C6A05A", coat: "#6B3A4E", accent: "#4338CA", skin: "#FFF1E5", shade: "#F3D5BF" },
  { bg: "#F0EBFA", ring: "#DED4F4", hair: "#664A88", coat: "#4C3566", accent: "#EC4899", skin: "#FFF0E6", shade: "#F2D4C0" },
  { bg: "#E9F5EE", ring: "#CFE9DA", hair: "#4A6059", coat: "#334E58", accent: "#7C3AED", skin: "#FFF0E4", shade: "#F1D3BE" },
];

const NARRATOR_PALETTE = {
  bg: "#EAEBF3",
  ring: "#D6D8E8",
  hair: "#363A4F",
  coat: "#2C324B",
  accent: "#5D36FE",
  skin: "#FCE5D2",
  shade: "#EBC8AE",
};

const FEMALE_BACK_HAIR_PATHS = [
  "M9.2 14.5 C8.5 21 8.8 29 10.2 35 L25.8 35 C27.2 29 27.5 21 26.8 14.5 C26.2 7.5 22.8 5 18 5 C13.2 5 9.8 7.5 9.2 14.5 Z",
  "M9.5 14.2 C9 19.5 9.8 24.5 12 26.6 L24 26.6 C26.2 24.5 27 19.5 26.5 14.2 C26 7.5 22.8 5.2 18 5.2 C13.2 5.2 10 7.5 9.5 14.2 Z",
  "M8.8 15 C8.2 22 9.5 28.5 11.4 33 L24.6 33 C26.5 28.5 27.8 22 27.2 15 C26.6 7.6 22.8 5.2 18 5.2 C13.2 5.2 9.4 7.6 8.8 15 Z",
];

const FEMALE_BANGS_PATHS = [
  "M11.2 14.5 C11.5 9.6 14.2 7.2 18 7.2 C21.8 7.2 24.5 9.6 24.8 14.5 C23.6 12.6 22.2 11.4 20.8 12.8 C19.5 11.2 17.8 11 16.4 13 C15 11.2 13 11.8 11.2 14.5 Z",
  "M11.2 15.2 C11.4 9.5 14.2 7.2 18 7.2 C21.8 7.2 24.6 9.5 24.8 15.2 C23.2 13 21.8 10.8 19.6 11.4 C17.6 11.9 15.2 12.8 11.2 15.2 Z",
  "M11.1 14.8 C11.4 9.6 14.2 7.2 18 7.2 C21.8 7.2 24.6 9.6 24.9 14.8 C23.8 13.2 22.4 11.8 21.2 11.8 C19.8 11.8 18.8 13.5 18 13.5 C17.2 13.5 16.2 11.8 14.8 11.8 C13.6 11.8 12.2 13.2 11.1 14.8 Z",
];

const MALE_BANGS_PATHS = [
  "M11.2 14.6 C11.3 9.2 14 6.8 18 6.8 C22 6.8 24.7 9.2 24.8 14.6 C23.4 12.6 22 11.4 20.6 13.2 C19.4 11.4 17.6 11.2 16 13.4 C14.6 11.6 12.8 12.2 11.2 14.6 Z",
  "M11.2 14.2 C11.2 8.8 14.2 6.5 18 6.5 C21.8 6.5 24.8 8.8 24.8 14.2 C23.5 11.8 21.5 10.2 18.4 11.5 C16.2 10.4 13.5 11.4 11.2 14.2 Z",
  "M11.1 14.4 C11.4 9.2 14.2 6.8 18 6.8 C21.8 6.8 24.6 9.2 24.9 14.4 C23.2 12.8 20.6 11.2 18 12.6 C15.4 11.2 12.8 12.8 11.1 14.4 Z",
];

const NARRATOR_BACK_HAIR =
  "M10.8 14.5 C10.6 9 13.5 5.6 18 5.6 C22.5 5.6 25.4 9 25.2 14.5 C25 18 24 20.5 22.5 21.5 L13.5 21.5 C12 20.5 11 18 10.8 14.5 Z";
const MALE_BACK_HAIR =
  "M10.4 14.8 C10 8.8 13.2 5.4 18 5.4 C22.8 5.4 26 8.8 25.6 14.8 C25.4 18.2 24.4 20.4 23 21.6 L13 21.6 C11.6 20.4 10.6 18.2 10.4 14.8 Z";
const NARRATOR_BANGS =
  "M11.4 14.2 C11.5 9.2 14.2 6.8 18 6.8 C21.8 6.8 24.5 9.2 24.6 14.2 C23.4 12.2 21.2 10.6 18.2 10.6 C15.2 10.6 12.8 12 11.4 14.2 Z";
const FEMALE_SIDE_STRANDS =
  "M11 13.6 C10.6 18 11.1 21.6 12.3 23.8 C11.8 20.6 12 17.5 12.4 14.2 Z M25 13.6 C25.4 18 24.9 21.6 23.7 23.8 C24.2 20.6 24 17.5 23.6 14.2 Z";

function hashString(str) {
  let h = 2166136261;
  const s = String(str || "");
  for (let i = 0; i < s.length; i += 1) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  h ^= h >>> 16;
  h = Math.imul(h, 2246822507);
  h ^= h >>> 13;
  h = Math.imul(h, 3266489909);
  h ^= h >>> 16;
  return h >>> 0;
}

export function initialsFor(label) {
  const cleaned = String(label || "").trim();
  if (!cleaned) return "?";
  const words = cleaned.split(/\s+/).filter(Boolean);
  if (words.length >= 2) {
    return (words[0][0] + words[words.length - 1][0]).toUpperCase();
  }
  return cleaned.slice(0, 2).toUpperCase();
}

export function computeAvatarSpec(name, gender = "unknown", role = "") {
  const g = String(gender || "unknown").toLowerCase();
  const seed = Object.hasOwn(SYSTEM_ROLE_LABELS, role) ? SYSTEM_ROLE_LABELS[role] : name;
  const h = hashString(seed || g);
  const isNarrator = g === "narrator";
  const isFemale = !isNarrator && (g === "female" || (g === "unknown" && (h & 1) === 1));
  const pal = isNarrator
    ? NARRATOR_PALETTE
    : (isFemale ? FEMALE_PALETTES[h % FEMALE_PALETTES.length] : MALE_PALETTES[h % MALE_PALETTES.length]);
  const styleIdx = (h >>> 3) % 3;

  return {
    isNarrator,
    isFemale,
    pal,
    backHairPath: isFemale
      ? FEMALE_BACK_HAIR_PATHS[styleIdx]
      : (isNarrator ? NARRATOR_BACK_HAIR : MALE_BACK_HAIR),
    bangsPath: isFemale
      ? FEMALE_BANGS_PATHS[styleIdx]
      : (isNarrator ? NARRATOR_BANGS : MALE_BANGS_PATHS[styleIdx]),
    tiePath: isFemale
      ? "M16.2 28.2 L18 29.6 L19.8 28.2 L19.3 31.2 L18 30.2 L16.7 31.2 Z"
      : "M17.1 26.8 L18.9 26.8 L19.4 33 L18 34.4 L16.6 33 Z",
    mouthPath: isFemale ? "M16.7 19.6 Q18 20.5 19.3 19.6" : "M16.9 19.8 Q18 20.2 19.1 19.8",
    eyeRy: isFemale ? 1.25 : 1.05,
  };
}

const DOM_ATTR_MAP = {
  strokeWidth: "stroke-width",
  strokeLinecap: "stroke-linecap",
};

export function buildAvatarShapes(spec) {
  const { isFemale, pal, backHairPath, bangsPath, tiePath, mouthPath, eyeRy } = spec;
  const shapes = [
    { tag: "circle", attrs: { cx: 18, cy: 18, r: 18, fill: pal.bg } },
    { tag: "circle", attrs: { cx: 13, cy: 10, r: 11, fill: "#FFFFFF", opacity: "0.35" } },
    { tag: "path", attrs: { d: backHairPath, fill: pal.hair } },
    {
      tag: "path",
      attrs: {
        d: "M5.5 36 C6.5 28.5 11 25.2 18 25.2 C25 25.2 29.5 28.5 30.5 36 Z",
        fill: pal.coat,
      },
    },
    { tag: "path", attrs: { d: "M14.2 25.3 L18 32.4 L21.8 25.3 Z", fill: "#FFFFFF" } },
    { tag: "path", attrs: { d: tiePath, fill: pal.accent } },
    { tag: "rect", attrs: { x: 15.8, y: 20.6, width: 4.4, height: 5.4, rx: 2, fill: pal.shade } },
    { tag: "circle", attrs: { cx: 11.8, cy: 16.4, r: 1.4, fill: pal.skin } },
    { tag: "circle", attrs: { cx: 24.2, cy: 16.4, r: 1.4, fill: pal.skin } },
    {
      tag: "path",
      attrs: {
        d: "M12.1 13.8 C12.1 9.6 23.9 9.6 23.9 13.8 C23.9 18.2 21.6 21.8 18 22.1 C14.4 21.8 12.1 18.2 12.1 13.8 Z",
        fill: pal.skin,
      },
    },
    { tag: "ellipse", attrs: { cx: 15.2, cy: 16.4, rx: 1.05, ry: eyeRy, fill: "#232634" } },
    { tag: "ellipse", attrs: { cx: 20.8, cy: 16.4, rx: 1.05, ry: eyeRy, fill: "#232634" } },
    { tag: "circle", attrs: { cx: 14.85, cy: 15.95, r: 0.38, fill: "#FFFFFF" } },
    { tag: "circle", attrs: { cx: 20.45, cy: 15.95, r: 0.38, fill: "#FFFFFF" } },
  ];

  if (isFemale) {
    shapes.push(
      { tag: "ellipse", attrs: { cx: 13.8, cy: 18.1, rx: 1.1, ry: 0.55, fill: "#F48FB1", opacity: "0.38" } },
      { tag: "ellipse", attrs: { cx: 22.2, cy: 18.1, rx: 1.1, ry: 0.55, fill: "#F48FB1", opacity: "0.38" } },
    );
  }

  shapes.push(
    {
      tag: "path",
      attrs: {
        d: mouthPath,
        fill: "none",
        stroke: "#9A6B5C",
        strokeWidth: "0.85",
        strokeLinecap: "round",
      },
    },
    { tag: "path", attrs: { d: bangsPath, fill: pal.hair } },
  );

  if (isFemale) {
    shapes.push({ tag: "path", attrs: { d: FEMALE_SIDE_STRANDS, fill: pal.hair } });
  }

  shapes.push({
    tag: "circle",
    attrs: { cx: 18, cy: 18, r: 17.5, fill: "none", stroke: pal.ring, strokeWidth: "1" },
  });

  return shapes;
}

function svgEl(tag, attrs = {}) {
  const el = typeof document.createElementNS === "function"
    ? document.createElementNS(SVG_NS, tag)
    : document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    el.setAttribute(DOM_ATTR_MAP[k] || k, String(v));
  }
  return el;
}

export function createAvatarSvg(name, gender = "unknown", size = 36, role = "") {
  const shapes = buildAvatarShapes(computeAvatarSpec(name, gender, role));

  const svg = svgEl("svg", {
    viewBox: "0 0 36 36",
    width: size,
    height: size,
    "aria-hidden": "true",
    class: "avatar-svg",
  });

  for (const shape of shapes) {
    svg.appendChild(svgEl(shape.tag, shape.attrs));
  }

  const wrap = document.createElement("span");
  wrap.className = "avatar-circle";
  wrap.appendChild(svg);
  return wrap;
}

export function AvatarSvg({ name = "", gender = "unknown", size = 36, role = "" }) {
  const shapes = buildAvatarShapes(computeAvatarSpec(name, gender, role));
  return React.createElement(
    "span",
    { className: "avatar-circle" },
    React.createElement(
      "svg",
      {
        viewBox: "0 0 36 36",
        width: size,
        height: size,
        "aria-hidden": "true",
        className: "avatar-svg",
      },
      shapes.map((shape, index) =>
        React.createElement(shape.tag, { key: index, ...shape.attrs }),
      ),
    ),
  );
}

export const avatars = {
  createAvatarSvg,
  initialsFor,
  AvatarSvg,
};
