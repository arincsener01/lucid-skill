// Where a graph's boxes, frames and arrows go: ELK places them, in sizes measured from their
// words. The same graph in the same width always comes out the same.
import type { ELK, ElkNode, ElkExtendedEdge } from "elkjs/lib/elk-api";
// elkjs is EPL-2.0: shipped as it is, a file of its own (its licence: public/licenses). The page
// loads it once, when it first has a graph to draw; the browser keeps it.
import elkUrl from "elkjs/lib/elk.bundled.js?url";
import type { Box, Boxes } from "./types";

export const FONT = "Inter, system-ui, sans-serif";
export const TITLE = { size: 15, line: 20 }, SMALL = { size: 13, line: 17 }, TAG = 16; // px

const pen = document.createElement("canvas").getContext("2d")!;

export interface Words { lines: string[]; width: number }

// Words on lines no wider than max. A longer word (a path, a name in code) breaks after a
// sign inside it when it can (total_|value), else where it must.
export function wrap(text: string, size: number, max: number): Words {
  pen.font = `400 ${size}px ${FONT}`;
  const wide = (s: string) => pen.measureText(s).width;
  const lines: string[] = [];
  let line = "";
  for (let word of text.split(" ").filter(Boolean)) {
    if (line && wide(`${line} ${word}`) <= max) {
      line += ` ${word}`;
      continue;
    }
    if (line) lines.push(line);
    while (wide(word) > max) {
      const chars = [...word];
      let n = chars.length - 1;
      while (n > 1 && wide(chars.slice(0, n).join("")) > max) n--;
      if (n < 1) break;
      for (let sign = n; sign > 1; sign--)
        if (/[./_\-:\\]/.test(chars[sign - 1])) {
          n = sign;
          break;
        }
      lines.push(chars.slice(0, n).join(""));
      word = chars.slice(n).join("");
    }
    line = word;
  }
  if (line) lines.push(line);
  return { lines, width: Math.ceil(Math.max(0, ...lines.map(wide))) };
}

// Text is measured in the page's own font, so it must be there first.
export const fontReady = (): Promise<unknown> =>
  Promise.all([TITLE.size, SMALL.size].map((s) => document.fonts.load(`400 ${s}px Inter`)));

let elk: Promise<ELK> | undefined;
function loadElk(): Promise<ELK> {
  const made = (window as unknown as { ELK?: new () => ELK }).ELK; // a saved run has it inline
  elk ??= made ? Promise.resolve(new made()) : new Promise<ELK>((ok, fail) => {
    const script = document.createElement("script");
    script.src = elkUrl;
    script.onload = () => ok(new (window as unknown as { ELK: new () => ELK }).ELK());
    script.onerror = () => {
      elk = undefined; // the next picture tries again
      script.remove();
      fail(new Error("ELK did not load"));
    };
    document.head.append(script);
  });
  return elk;
}

export type Point = [number, number];
export interface Place { x: number; y: number; w: number; h: number }
export interface Layout {
  width: number;
  height: number;
  boxes: (Place & { box: Box; lines: string[] })[];
  frames: (Place & { id: string; lines: string[] })[];
  arrows: { points: Point[]; dashed: boolean; label: string[]; at: Place | null }[];
}

interface Fit { box: number; label: number; gap: number; layers: number; pad: number }
const ROOMY: Fit = { box: 190, label: 130, gap: 34, layers: 46, pad: 14 };
const TIGHT: Fit = { box: 120, label: 100, gap: 16, layers: 34, pad: 9 };
const TINY: Fit = { box: 84, label: 76, gap: 10, layers: 28, pad: 7 };

const KEPT = 60;
const known = new Map<string, Promise<Layout>>(); // a run opened again is instant

function placed(graph: Boxes, direction: string, fit: Fit): Promise<Layout> {
  const key = JSON.stringify([graph, direction, fit.box]);
  let found = known.get(key);
  if (!found) {
    found = place(graph, direction, fit);
    found.catch(() => known.delete(key));
    known.set(key, found);
    if (known.size > KEPT) known.delete(known.keys().next().value!);
  }
  return found;
}

// The first layout that fits, so that its words need not shrink: as asked, else tighter, else
// turned (top down or left to right). When none fits, the least wide.
export async function layout(graph: Boxes, room: number): Promise<Layout> {
  const turned = graph.direction === "TD" ? "LR" : "TD";
  let best: Layout | undefined;
  for (const [direction, fit] of [[graph.direction, ROOMY], [graph.direction, TIGHT], [turned, ROOMY],
    [turned, TIGHT], [graph.direction, TINY], [turned, TINY]] as [string, Fit][]) {
    const found = await placed(graph, direction, fit);
    if (found.width <= room) return found;
    if (!best || found.width < best.width) best = found;
  }
  return best!;
}

async function place(graph: Boxes, direction: string, fit: Fit): Promise<Layout> {
  const [engine] = await Promise.all([loadElk(), fontReady()]);
  const boxes = new Map(graph.nodes.map((box) => {
    const words = wrap(box.title, TITLE.size, fit.box);
    const tag = box.tag ? wrap(box.tag, SMALL.size, Infinity).width : 0;
    const side = fit.pad + (box.shape === "decision" ? 14 : 0); // room for its pointed ends
    return [box.id, {
      box, lines: words.lines, w: Math.max(words.width, tag) + 2 * side,
      h: words.lines.length * TITLE.line + (box.tag ? TAG : 0) + 2 * fit.pad,
    }];
  }));
  const frames = new Map(graph.groups.map((g) => [g.id, { id: g.id, ...wrap(g.title, SMALL.size, fit.box) }]));
  const labels = graph.edges.map((e) => wrap(e.label, SMALL.size, fit.label));

  const inside = (group: string | null): ElkNode[] => [
    ...graph.nodes.filter((n) => n.group === group).map((n) => {
      const { w, h } = boxes.get(n.id)!;
      return { id: n.id, width: w, height: h };
    }),
    ...graph.groups.filter((g) => g.parent === group).map((g) => {
      const { lines, width } = frames.get(g.id)!;
      const top = lines.length * SMALL.line + 16;
      return {
        id: g.id, children: inside(g.id),
        layoutOptions: {
          "elk.padding": `[top=${top},left=${fit.pad},bottom=${fit.pad},right=${fit.pad}]`,
          "elk.nodeSize.constraints": "MINIMUM_SIZE",
          "elk.nodeSize.minimum": `(${width + 20},${top + fit.pad})`,
        },
      };
    }),
  ];
  const edges: ElkExtendedEdge[] = graph.edges.map((e, i) => ({
    id: `e${i}`, sources: [e.source], targets: [e.target],
    labels: labels[i].lines.length
      ? [{ text: e.label, width: labels[i].width + 6, height: labels[i].lines.length * SMALL.line }] : [],
  }));
  const out: ElkNode = await engine.layout<ElkNode>({
    id: "root", children: inside(null), edges,
    layoutOptions: {
      "elk.algorithm": "layered",
      "elk.direction": direction === "TD" ? "DOWN" : "RIGHT",
      "elk.hierarchyHandling": "INCLUDE_CHILDREN",
      "elk.edgeRouting": "ORTHOGONAL",
      "elk.randomSeed": "1",
      "elk.layered.considerModelOrder.strategy": "NODES_AND_EDGES",
      "elk.padding": "[top=6,left=6,bottom=6,right=6]",
      "elk.spacing.nodeNode": String(fit.gap),
      "elk.layered.spacing.nodeNodeBetweenLayers": String(fit.layers),
      "elk.spacing.edgeNode": "12",
      // every place is told from the picture's corner, however deep its frame
      "org.eclipse.elk.json.shapeCoords": "ROOT",
      "org.eclipse.elk.json.edgeCoords": "ROOT",
    },
  });

  const found: Layout = { width: out.width!, height: out.height!, boxes: [], frames: [], arrows: [] };
  const spot = (s: { x?: number; y?: number; width?: number; height?: number }): Place =>
    ({ x: s.x ?? 0, y: s.y ?? 0, w: s.width ?? 0, h: s.height ?? 0 });
  const walk = (nodes: ElkNode[]) => nodes.forEach((n) => {
    const box = boxes.get(n.id), frame = frames.get(n.id);
    if (box) found.boxes.push({ ...box, ...spot(n) });
    if (frame) found.frames.push({ ...frame, ...spot(n) });
    walk(n.children ?? []);
  });
  walk(out.children ?? []);
  found.boxes.sort((a, b) => a.y - b.y || a.x - b.x); // j and k go as one reads
  const drawn = new Map((out.edges ?? []).map((e) => [e.id, e]));
  graph.edges.forEach((e, i) => {
    const edge = drawn.get(`e${i}`);
    const points = (edge?.sections ?? []).flatMap((s) =>
      [s.startPoint, ...(s.bendPoints ?? []), s.endPoint].map((p): Point => [p.x, p.y]));
    const at = edge?.labels?.[0];
    if (points.length > 1) found.arrows.push({ points, dashed: e.dashed, label: labels[i].lines, at: at ? spot(at) : null });
  });
  return found;
}
