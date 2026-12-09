// In a pane `luseit open` passes the terminal's colours (OSC 10/11) as ?bg=…&fg=…: the page
// paints no background, the terminal shows through, and every tone is mixed from those two.
// Without both, ink and paper come from ?theme= or the system setting, and the page paints its
// paper: on a guess, ink alone could be unreadable on the terminal's own background.
// Nothing animates: in terminal-browser every changed pixel is sent to the terminal.

const Q = new URLSearchParams(location.search);
const hex = (c: string | null) => (c && /^#?[0-9a-f]{6}$/i.test(c) ? `#${c.replace("#", "")}` : null);
const rgb = (c: string) => [16, 8, 0].map((s) => (parseInt(c.slice(1), 16) >> s) & 255);
const lum = (c: string) => {
  const [r, g, b] = rgb(c).map((v) => (v / 255 <= 0.04045 ? v / 255 / 12.92 : ((v / 255 + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};
const BG = hex(Q.get("bg")), FG = hex(Q.get("fg"));
const TERM = BG && FG ? { bg: BG, fg: FG } : null;
const DARK = TERM
  ? lum(TERM.bg) < lum(TERM.fg)
  : Q.get("theme")
    ? Q.get("theme") === "dark"
    : matchMedia("(prefers-color-scheme: dark)").matches;

export const INK = TERM?.fg ?? (DARK ? "#e6e6e6" : "#111111");
export const PAPER = TERM?.bg ?? (DARK ? "#111111" : "#ffffff");

export function mix(a: string, b: string, t: number): string {
  const x = rgb(a), y = rgb(b);
  return "#" + x.map((v, i) => Math.round(v * t + y[i] * (1 - t)).toString(16).padStart(2, "0")).join("");
}

// A quieter ink that can still be read: a terminal's two colours may be close to begin with.
function quiet(t: number, contrast: number): string {
  const of = (c: string) => {
    const [x, y] = [lum(c), lum(PAPER)];
    return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
  };
  while (t < 1 && of(mix(INK, PAPER, t)) < contrast) t += 0.02;
  return mix(INK, PAPER, Math.min(t, 1));
}

export function applyTheme(): void {
  const root = document.documentElement.style;
  root.setProperty("--ink", INK);
  root.setProperty("--soft", quiet(0.68, 4.5));
  root.setProperty("--faint", quiet(0.48, 3));
  root.setProperty("--ghost", mix(INK, PAPER, 0.3));
  root.setProperty("--hair", mix(INK, PAPER, 0.14));
  root.setProperty("--solid", PAPER);
  if (!TERM) root.setProperty("--paper", PAPER);
  root.colorScheme = DARK ? "dark" : "light";
}
