// Card catalogue palette: verbatim spec colours, one source (theme.css, ruling R18), WCAG AA in both themes.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { PAIRS, contrast, palettes, resolvePairs } from "./theme";

const here = (rel: string): string => fileURLToPath(new URL(rel, import.meta.url));
const CSS = readFileSync(here("./theme.css"), "utf8");
const { light, dark } = palettes(CSS);
const PAIRS_LIGHT = resolvePairs(light);
const PAIRS_DARK = resolvePairs(dark);

const ROLES = ["--stock", "--drawer", "--face", "--ruled", "--ink", "--muted", "--muted-drawer", "--stamp", "--rule", "--focus"];

test("both_themes_define_every_role", () => {
  for (const p of [light, dark]) expect(Object.keys(p).sort()).toEqual([...ROLES].sort());
});

test("spec_colours_verbatim", () => {
  for (const x of ["#dfe6ec", "#cdd7e0", "#fbfcfd", "#d6e2ee", "#1e2a44", "#5c6b80", "#8a2c2c", "#b9c6d2"]) expect(CSS).toContain(x);
  expect(light).toMatchObject({ "--stock": "#dfe6ec", "--drawer": "#cdd7e0", "--face": "#fbfcfd", "--ruled": "#d6e2ee",
    "--ink": "#1e2a44", "--muted": "#5c6b80", "--muted-drawer": "#4a586c", "--stamp": "#8a2c2c", "--rule": "#b9c6d2" });
  expect(dark).toMatchObject({ "--stock": "#121a28", "--drawer": "#18233a", "--face": "#1e2a40", "--ruled": "#2a3852",
    "--ink": "#e8edf4", "--muted": "#a7b4c6", "--stamp": "#f08c8c", "--rule": "#3a4a66" });
});

test("focus_is_ink_in_both_themes", () => { // R19
  expect(light["--focus"]).toBe(light["--ink"]);
  expect(dark["--focus"]).toBe(dark["--ink"]);
});

test("contrast_matches_known_values", () => {
  expect(contrast("#000000", "#ffffff")).toBeCloseTo(21, 5);
  expect(contrast("#5c6b80", "#fbfcfd")).toBeCloseTo(5.28, 1);
  expect(contrast("#5c6b80", "#cdd7e0")).toBeLessThan(4.5); // why muted ink stays off the drawer
});

test("palette_meets_wcag_aa", () => {
  expect(PAIRS.length).toBeGreaterThan(10);
  for (const [fg, bg] of PAIRS_LIGHT.concat(PAIRS_DARK)) expect([fg, bg]).toEqual([expect.stringMatching(/^#[0-9a-f]{6}$/), expect.stringMatching(/^#[0-9a-f]{6}$/)]);
  const fails = PAIRS_LIGHT.concat(PAIRS_DARK).filter(([fg, bg, min]) => contrast(fg, bg) < min);
  expect(fails).toEqual([]);
});

test("muted_ink_only_on_card_face", () => {
  expect(PAIRS_LIGHT.filter(([f]) => f === "#5c6b80").length).toBeGreaterThan(0);
  expect(PAIRS_LIGHT.filter(([f]) => f === "#5c6b80").every(([, b]) => b === "#fbfcfd")).toBe(true);
});

test("focus_ring_and_control_borders_reach_3_to_1_on_every_background", () => { // WCAG 1.4.11, R19
  for (const bg of ["--stock", "--drawer", "--face"]) {
    expect(PAIRS).toContainEqual(["--focus", bg, 3]);
  }
  for (const p of [light, dark]) {
    for (const bg of ["--stock", "--drawer", "--face"]) expect(contrast(p["--focus"], p[bg])).toBeGreaterThanOrEqual(3);
  }
});

test("css_colours_come_only_from_theme_css", () => { // R18: one place for the palette
  for (const f of ["./layout.css", "./card.css"]) expect(readFileSync(here(f), "utf8")).not.toMatch(/#[0-9a-f]{3,8}\b|rgba?\(|hsla?\(/i);
});

test("muted_ink_is_used_only_in_card_css", () => {
  expect(readFileSync(here("./layout.css"), "utf8")).not.toMatch(/var\(--muted\)/);
});

test("reduced_motion_is_respected", () => {
  const all = ["./theme.css", "./layout.css", "./card.css"].map(f => readFileSync(here(f), "utf8")).join("\n");
  expect(all).toMatch(/@media \(prefers-reduced-motion: reduce\)/);
});
