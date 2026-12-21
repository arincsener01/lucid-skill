// What /api/runs/<id> sends: one run as the page draws it (src/luseit/web/page.py).

export interface RunRow {
  id: string;
  title: string;
  active: boolean;
  started_at: string;
  ended_at: string | null;
  followed: boolean;
  status: string | null;
}

export interface FileDiff {
  path: string;
  lines: [string, string][]; // (" " | "+" | "-", text); a hunk header comes as " "
  cut: number;
  hunks?: Record<string, { start: number; end: number; truncated: boolean }>;
  // a changed block (a run of + / − lines, counted from 0) told in words (NAR-80)
  notes?: Record<string, { what: string; why: string; test: string; history?: string | null }>;
}

// A picture as data (src/luseit/web/drawing.py). view: what a part opens; null: nothing.
export interface Box {
  id: string;
  title: string;
  tag: string;
  kind: "new" | "changed" | "same" | "cause" | "fix" | "proof" | "plain";
  shape: "box" | "rounded" | "decision";
  group: string | null;
  view: string | null;
}
export interface Boxes {
  type: "graph";
  direction: "TD" | "LR";
  nodes: Box[];
  edges: { source: string; target: string; label: string; dashed: boolean }[];
  groups: { id: string; title: string; parent: string | null }[];
}
export interface Sequence {
  type: "sequence";
  parts: { title: string; view: string | null }[];
  calls: { from: number; to: number; title: string; reply: boolean; view: string | null }[];
}

interface Base {
  title: string;
  takeaway: string;
  refs?: string[];
  next?: [string, string][]; // label, view id
}

export type View = Base &
  (
    | { kind: "diagram"; drawing: Boxes | Sequence; illustration: string } // illustration: what no fact backs
    | { kind: "diff"; file: string; binary: boolean; focus?: string; unavailable?: boolean }
    | { kind: "test"; passed: boolean; status?: "passed" | "failed" | "unknown"; check?: string }
    | { kind: "history"; scope: string; rows: {
        ref: string; kind: "test_run" | "build_run" | "edit"; label: string; title: string;
        detail: string; status?: "passed" | "failed" | "unknown"; view?: string;
        next?: [string, string][];
      }[] }
    | { kind: "where"; files: { path: string; gist: string; stat: string; view: string }[] }
    | { kind: "claims"; rows: { said: string; tone: "ok" | "bad" | "open" | "unsaid"; ev: string }[] }
    | { kind: "impact"; rows: { area: string; text: string; refs?: string[]; shots?: Shot[]; next?: [string, string][] }[]; drawing?: Boxes; illustration?: string } // drawing: a part from the inside
    | {
        kind: "decision";
        question: string;
        command: string;  // where an irreversible action was found
        options: { label: string; effect: string; instr: string }[];
      }
  );

export interface RunPage {
  agent: string;
  harness: string;
  run: RunRow;
  duration: string;
  language?: string; // the run's language: the page's own words (ui) are in it
  ui?: Record<string, string>;
  headline: string;
  why: string;
  result: string;
  done?: string[]; // irreversible actions the user asked for
  cost?: string; // what luseit's own report cost, in words
  marks: { text: string; kind: "underline" | "circle" | "strike" | "bracket"; view: string }[]; // phrases of the headline, why, the result or a view
  status: string | null;
  status_text: string;
  proof: string; // the test runs, counted from the log
  needs: { text: string; view: string }[];
  report: { hold: number; wrong: number; open: number; unsaid: number } | null;
  checking: boolean;
  plan: { source: string; steps: { text: string; done: boolean; note: string; view: string | null }[] } | null;
  picture: string | null;
  lenses: [string, string][];
  views: Record<string, View>;
  facts: Record<string, [string, string]>; // id -> kind, summary
  links: { kind: string; ref: string; url: string }[];
}

// A screenshot under an impact line; src is empty when the screen was not captured (NAR-81).
export type Shot = { label: string; src: string; caption: string };
