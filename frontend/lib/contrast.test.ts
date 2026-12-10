import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

/** WCAG 2.x contrast ratio between two #rrggbb colours. */
function contrast(a: string, b: string): number {
  const lum = (hex: string) => {
    const [r, g, bl] = [1, 3, 5].map((i) => {
      const c = parseInt(hex.slice(i, i + 2), 16) / 255;
      return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * bl;
  };
  const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

const css = readFileSync(join(__dirname, "../app/globals.css"), "utf8");
const token = (name: string) => {
  const m = new RegExp(`--${name}:\\s*(#[0-9a-fA-F]{6});`).exec(css);
  if (!m) throw new Error(`token --${name} not found`);
  return m[1];
};

describe("colour tokens meet WCAG AA (4.5:1) for text", () => {
  const texts = ["text", "text-2", "muted", "subtle", "accent", "danger", "warn", "info"];
  const surfaces = ["bg", "bg-side", "surface", "surface-2", "surface-3", "hover"];
  for (const t of texts)
    for (const s of surfaces)
      it(`--${t} on --${s}`, () => {
        expect(contrast(token(t), token(s))).toBeGreaterThanOrEqual(4.5);
      });

  it("accent ink on the accent button", () => {
    expect(contrast(token("accent-ink"), token("accent"))).toBeGreaterThanOrEqual(4.5);
  });

});

/** An rgba() tint token composited over an opaque surface, as the browser paints it. */
function tinted(name: string, over: string): string {
  const m = new RegExp(`--${name}:\\s*rgba\\((\\d+),\\s*(\\d+),\\s*(\\d+),\\s*([0-9.]+)\\);`).exec(css);
  if (!m) throw new Error(`token --${name} not found`);
  const alpha = Number(m[4]);
  const base = [1, 3, 5].map((i) => parseInt(over.slice(i, i + 2), 16));
  return (
    "#" +
    [1, 2, 3]
      .map((k, i) => Math.round(Number(m[k]) * alpha + base[i] * (1 - alpha)))
      .map((v) => v.toString(16).padStart(2, "0"))
      .join("")
  );
}

describe("text on tinted badges and notices meets WCAG AA", () => {
  const pairs: [string, string][] = [
    ["warn", "warn-soft"], // keyword-search badge, notices
    ["accent", "accent-soft"], // semantic-search badge
    ["text-2", "warn-soft"], // inline retrieval note
    ["text", "warn-soft"],
    ["muted", "warn-soft"],
    ["text", "danger-soft"],
    ["muted", "danger-soft"],
  ];
  for (const [fg, tint] of pairs)
    for (const surface of ["bg", "surface"])
      it(`--${fg} on --${tint} over --${surface}`, () => {
        expect(contrast(token(fg), tinted(tint, token(surface)))).toBeGreaterThanOrEqual(4.5);
      });
});
