// The page's own words, in the run's language: luseit sends them with the run (i18n.py, "ui.*").
// A key the file does not carry shows as itself: a page saved by an older luseit still draws.

let WORDS: Record<string, string> = {};

export function useWords(words: Record<string, string> | undefined) {
  WORDS = words ?? {};
}

// t("facts", { n: 2 }): "{n}" filled; with n, the key's .one / .other form when it has one.
export function t(key: string, vars: Record<string, string | number> = {}): string {
  const n = vars.n;
  const form = typeof n === "number" && `${key}.other` in WORDS ? `${key}.${n === 1 ? "one" : "other"}` : key;
  return (WORDS[form] ?? form).replace(/\{(\w+)\}/g, (_, v: string) => String(vars[v] ?? ""));
}
