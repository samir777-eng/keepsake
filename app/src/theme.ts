// The palette's text/background pairs and the WCAG contrast maths. The colours themselves live only in theme.css
// (ruling R18); the test reads both themes out of it and checks every pair below.

export type Palette = Record<string, string>;

/** Every foreground/background pair the CSS actually draws, by role, with its WCAG AA minimum: 4.5 for text, 3 for
 *  large text and UI parts (focus ring, control borders, the stamp's frame). Keep in step with layout.css/card.css. */
export const PAIRS: [fg: string, bg: string, min: number][] = [
  // body text and titles
  ["--ink", "--stock", 4.5], ["--ink", "--drawer", 4.5], ["--ink", "--face", 4.5],
  // note lines may touch a ruled line (1px, under the line's text)
  ["--ink", "--ruled", 4.5],
  // the primary button: face-coloured words on an ink button
  ["--face", "--ink", 4.5],
  // small meta text: card-face muted ink on the card face only; elsewhere the darker drawer variant
  ["--muted", "--face", 4.5],
  ["--muted-drawer", "--drawer", 4.5], ["--muted-drawer", "--stock", 4.5], ["--muted-drawer", "--face", 4.5],
  // the stamp and the attention count: red on the card face, the drawer and the active (stock) entry
  ["--stamp", "--face", 4.5], ["--stamp", "--drawer", 4.5], ["--stamp", "--stock", 4.5],
  // focus ring (= ink) on every background (R19)
  ["--focus", "--stock", 3], ["--focus", "--drawer", 3], ["--focus", "--face", 3],
  // control borders: quiet buttons on the card, checkboxes in the list
  ["--muted", "--face", 3], ["--muted-drawer", "--stock", 3], ["--muted-drawer", "--drawer", 3],
];

const ROLE = /(--[a-z-]+):\s*(#[0-9a-f]{6})\s*;/gi;

function block(css: string, selector: string): string {
  const at = css.indexOf(selector + " {");
  if (at < 0) throw new Error(`theme.css has no ${selector} block`);
  const open = css.indexOf("{", at);
  return css.slice(open + 1, css.indexOf("}", open));
}

const roles = (body: string): Palette =>
  Object.fromEntries([...body.matchAll(ROLE)].map(m => [m[1], m[2].toLowerCase()]));

/** Both themes' role colours as written in theme.css. The dark theme is written twice (the OS setting and the
 *  [data-theme="dark"] override); they must agree. */
export function palettes(css: string): { light: Palette; dark: Palette } {
  const light = roles(block(css, ":root"));
  const dark = roles(block(css, ':root[data-theme="dark"]'));
  const os = roles(block(css, ':root:not([data-theme="light"])'));
  if (JSON.stringify(os) !== JSON.stringify(dark)) throw new Error("theme.css: the two dark blocks differ");
  return { light, dark };
}

/** The role pairs as hex colours of one theme. */
export function resolvePairs(p: Palette): [string, string, number][] {
  return PAIRS.map(([fg, bg, min]) => {
    if (!p[fg] || !p[bg]) throw new Error(`no colour for ${fg} or ${bg}`);
    return [p[fg], p[bg], min];
  });
}

function luminance(hex: string): number {
  const n = parseInt(hex.slice(1), 16);
  const [r, g, b] = [(n >> 16) & 255, (n >> 8) & 255, n & 255].map(c => {
    const s = c / 255;
    return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** WCAG 2 contrast ratio of two #rrggbb colours (1 to 21). */
export function contrast(fg: string, bg: string): number {
  const [a, b] = [luminance(fg), luminance(bg)].sort((x, y) => y - x);
  return (a + 0.05) / (b + 0.05);
}

/** Follow the OS (null) or force a theme. */
export function setTheme(theme: "light" | "dark" | null): void {
  if (theme) document.documentElement.dataset.theme = theme;
  else delete document.documentElement.dataset.theme;
}
