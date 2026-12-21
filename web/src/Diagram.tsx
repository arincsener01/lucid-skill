import { STATIC, viewHref } from "./still";
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import rough from "roughjs";
import type { Drawable, Options } from "roughjs/bin/core";
import { FONT, SMALL, TAG, TITLE, fontReady, layout, wrap, type Layout, type Point } from "./layout";
import { INK, PAPER, mix } from "./theme";
import type { Boxes, Sequence } from "./types";
import { t } from "./words";

// Drawn by hand, always the same way: the seed is fixed. Meaning is in the line, not in colour:
// heavy and hatched = look at this, dashed = didn't change. Text is plain text, never markup.
const SEED = 4;
const COLUMN = 110; // a sequence's part needs this much, in px, to be read
const pen = rough.generator();
const LINE: Options = { seed: SEED, stroke: INK, strokeWidth: 1.3, roughness: 0.9 };
// one stroke: the dashes of two would fill each other's gaps
const DASHED: Options = { ...LINE, disableMultiStroke: true };
const QUIET = mix(INK, PAPER, 0.5);

function Drawn({ of, dashed }: { of: Drawable; dashed?: boolean }) {
  return pen.toPaths(of).map((p, i) => (
    <path key={i} d={p.d} stroke={p.stroke} strokeWidth={p.strokeWidth} fill={p.fill || "none"}
      strokeDasharray={dashed ? "5 4" : undefined} />
  ));
}

function Arrow({ points, dashed }: { points: Point[]; dashed: boolean }) {
  const [x, y] = points[points.length - 1], [px, py] = points[points.length - 2];
  const way = Math.atan2(y - py, x - px);
  const wing = (turn: number): Point => [x - 9 * Math.cos(way + turn), y - 9 * Math.sin(way + turn)];
  return (
    <>
      <Drawn of={pen.linearPath(points, dashed ? DASHED : { ...LINE, roughness: 0.6 })} dashed={dashed} />
      <Drawn of={pen.linearPath([wing(0.45), [x, y], wing(-0.45)], { ...LINE, roughness: 0.4 })} />
    </>
  );
}

// Lines of text, the first one's top at y. A halo of paper keeps them readable on a line: a
// copy below them, as a stroke of their own would cover their underline.
function Text({ lines, x, y, font, middle = true, halo, className }: {
  lines: string[]; x: number; y: number; font: { size: number; line: number };
  middle?: boolean; halo?: boolean; className?: string;
}) {
  const type = { fontFamily: FONT, fontSize: font.size, textAnchor: middle ? "middle" : "start" } as const;
  const words = lines.map((l, i) => <tspan key={i} x={x} y={y + (i + 0.75) * font.line}>{l}</tspan>);
  return (
    <>
      {halo && <text {...type} aria-hidden="true" stroke={PAPER} strokeWidth={5} strokeLinejoin="round">{words}</text>}
      <text {...type} className={className}>{words}</text>
    </>
  );
}

// Only a part with something behind it can be reached and clicked; its words are underlined.
function Part({ view, name, open, children }: {
  view: string | null; name: string; open: (id: string) => void; children: ReactNode;
}) {
  if (!view) return <g>{children}</g>;
  if (STATIC) return <a href={viewHref(view)} aria-label={t("part_open", { name })}><g className="hot">{children}</g></a>;
  return (
    <g className="hot" tabIndex={0} role="link" aria-label={t("part_open", { name })} onClick={() => open(view)}
      onKeyDown={(e) => { if (e.key === "Enter") open(view); }}>
      {children}
    </g>
  );
}

function Picture({ title, width, height, children }: { title: string; width: number; height: number; children: ReactNode }) {
  return (
    <svg role="group" aria-label={title} width={width} height={height} viewBox={`0 0 ${width} ${height}`}>{children}</svg>
  );
}

function shape(box: Layout["boxes"][number], o: Options): Drawable {
  const { x, y, w, h } = box;
  if (box.box.shape === "decision")
    return pen.polygon([[x + 12, y], [x + w - 12, y], [x + w, y + h / 2], [x + w - 12, y + h], [x + 12, y + h], [x, y + h / 2]], o);
  if (box.box.shape === "rounded") {
    const r = Math.min(16, h / 2);
    return pen.path(`M${x + r} ${y}H${x + w - r}Q${x + w} ${y} ${x + w} ${y + r}V${y + h - r}Q${x + w} ${y + h} ${x + w - r} ${y + h}H${x + r}Q${x} ${y + h} ${x} ${y + h - r}V${y + r}Q${x} ${y} ${x + r} ${y}Z`, o);
  }
  return pen.rectangle(x, y, w, h, o);
}

function Graph({ graph, title, room, open }: { graph: Boxes; title: string; room: number; open: (id: string) => void }) {
  const [laid, setLaid] = useState<Layout | null>(null);
  const [failed, setFailed] = useState(false);
  // Every live update brings new objects: place them again only when the picture itself changed.
  const same = JSON.stringify(graph);
  useEffect(() => {
    let current = true;
    layout(graph, room).then(
      (l) => { if (current) { setLaid(l); setFailed(false); } },
      () => { if (current) setFailed(true); },
    );
    return () => { current = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [same, room]);

  if (failed) return <p className="faint">{t("picture_failed")}</p>;
  if (!laid) return null;
  return (
    <Picture title={title} width={laid.width} height={laid.height}>
      {laid.frames.map((f) => (
        <Drawn key={f.id} of={pen.rectangle(f.x, f.y, f.w, f.h, { ...LINE, stroke: QUIET, strokeWidth: 1 })} />
      ))}
      {laid.arrows.map((a, i) => <Arrow key={i} points={a.points} dashed={a.dashed} />)}
      {laid.frames.map((f) => ( // over the arrows: one may cross a frame's title
        <Text key={f.id} lines={f.lines} x={f.x + 10} y={f.y + 8} font={SMALL} middle={false} className="quiet" halo />
      ))}
      {laid.arrows.map((a, i) => a.at && (
        <Text key={i} lines={a.label} x={a.at.x + a.at.w / 2} y={a.at.y} font={SMALL} halo />
      ))}
      {laid.boxes.map((b) => {
        const cause = b.box.kind === "cause", same = b.box.kind === "same";
        const top = b.y + (b.h - b.lines.length * TITLE.line - (b.box.tag ? TAG : 0)) / 2;
        return (
          <Part key={b.box.id} view={b.box.view} name={[b.box.tag, b.box.title].filter(Boolean).join(": ")} open={open}>
            <Drawn of={shape(b, { seed: SEED, stroke: "none", fill: PAPER, fillStyle: "solid", roughness: 0 })} />
            {cause && <Drawn of={shape(b, { seed: SEED, stroke: "none", fill: mix(INK, PAPER, 0.22), hachureGap: 7, fillWeight: 1 })} />}
            <Drawn of={shape(b, same ? { ...DASHED, stroke: QUIET } : { ...LINE, strokeWidth: cause ? 2.6 : 1.3 })} dashed={same} />
            {b.box.tag && <Text lines={[b.box.tag]} x={b.x + b.w / 2} y={top} font={{ size: 11, line: TAG }} className="quiet" halo={cause} />}
            <Text lines={b.lines} x={b.x + b.w / 2} y={top + (b.box.tag ? TAG : 0)} font={TITLE}
              className={same ? "title quiet" : "title"} halo={cause} />
          </Part>
        );
      })}
    </Picture>
  );
}

// Parts side by side, calls in order from top to bottom. It is never shrunk: words wrap instead.
function Calls({ seq, title, room, open }: { seq: Sequence; title: string; room: number; open: (id: string) => void }) {
  const [ready, setReady] = useState(false); // words are measured in the page's font
  useEffect(() => {
    let current = true;
    const done = () => { if (current) setReady(true); };
    fontReady().then(done, done);
    return () => { current = false; };
  }, []);
  if (!ready) return null;

  const column = Math.min(190, room / seq.parts.length);
  const middle = (i: number) => column * (i + 0.5);
  const heads = seq.parts.map((p) => wrap(p.title, TITLE.size, column - 32));
  const tall = Math.max(...heads.map((h) => h.lines.length)) * TITLE.line + 18;
  let y = 4 + tall + 16;
  const calls = seq.calls.map((call) => {
    const from = middle(call.from), to = middle(call.to);
    const words = wrap(call.title, SMALL.size, Math.abs(to - from) - 18);
    const top = y;
    const line = top + words.lines.length * SMALL.line + 7;
    y = line + 18;
    return { call, from, to, words, top, line };
  });
  return (
    <Picture title={title} width={column * seq.parts.length} height={y}>
      {seq.parts.map((_, i) => (
        <path key={i} d={`M${middle(i)} ${4 + tall}V${y - 4}`} stroke={QUIET} strokeWidth={1} fill="none" />
      ))}
      {seq.parts.map((p, i) => {
        const w = Math.min(column - 8, heads[i].width + 24), x = middle(i) - w / 2;
        return (
          <Part key={i} view={p.view} name={p.title} open={open}>
            <rect x={x} y={4} width={w} height={tall} fill={PAPER} />
            <Drawn of={pen.rectangle(x, 4, w, tall, LINE)} />
            <Text lines={heads[i].lines} x={middle(i)} y={4 + (tall - heads[i].lines.length * TITLE.line) / 2} font={TITLE} className="title" />
          </Part>
        );
      })}
      {calls.map(({ call, from, to, words, top, line }, i) => (
        <Part key={i} view={call.view} name={call.title} open={open}>
          <rect x={Math.min(from, to)} y={top} width={Math.abs(to - from)} height={line - top + 6} fill="transparent" />
          <Arrow points={[[from, line], [to + (to > from ? -2 : 2), line]]} dashed={call.reply} />
          <Text lines={words.lines} x={(from + to) / 2} y={top} font={SMALL} className="title" halo />
        </Part>
      ))}
    </Picture>
  );
}

// What the lines mean and what opens, and nothing the picture does not have.
function legend(d: Boxes | Sequence, illustration: string, listed: boolean): string {
  const graph = d.type === "graph";
  const views = (graph ? d.nodes : listed ? d.calls : [...d.parts, ...d.calls]).map((p) => p.view).filter(Boolean) as string[];
  const tests = views.filter((v) => v.startsWith("test:")).length;
  const what = tests === 0 ? "change" : tests === views.length ? "test" : "both";
  return [
    graph && d.nodes.some((n) => n.kind === "cause") && t("legend.cause"),
    graph && d.nodes.some((n) => n.kind === "same") && t("legend.same"),
    graph && d.edges.some((e) => e.dashed) && t("legend.moved"),
    !graph && !listed && d.calls.some((c) => c.reply) && t("legend.reply"),
    views.length > 0 && t(`legend.opens.${what}`),
    illustration && t("legend.illustration", { what: illustration }),
  ].filter(Boolean).join("  ");
}

export function Diagram({ drawing, title, illustration, open }: {
  drawing: Boxes | Sequence; title: string; illustration: string; open: (id: string) => void;
}) {
  const place = useRef<HTMLElement>(null);
  const [room, setRoom] = useState(0);
  useLayoutEffect(() => { // a pane can be made narrower while the page is open
    const el = place.current!;
    const measure = () => setRoom(Math.floor(el.clientWidth));
    measure();
    const watch = new ResizeObserver(measure);
    watch.observe(el);
    return () => watch.disconnect();
  }, []);

  const listed = drawing.type === "sequence" && room > 0 && room / drawing.parts.length < COLUMN;
  return (
    <>
      <figure className={listed ? "diagram listed" : "diagram"} ref={place}>
        {room === 0 ? null : drawing.type === "graph" ? (
          <Graph graph={drawing} title={title} room={room} open={open} />
        ) : !listed ? (
          <Calls seq={drawing} title={title} room={room} open={open} />
        ) : (
          <ol className="calls" aria-label={title}>
            {drawing.calls.map((c, i) => (
              <li key={i}>
                <span className="ev">{drawing.parts[c.from].title} → {drawing.parts[c.to].title}</span>
                {c.view ? <a className="go" href={STATIC ? viewHref(c.view) : "#"} onClick={(e) => { e.preventDefault(); open(c.view!); }}>{c.title}</a> : c.title}
              </li>
            ))}
          </ol>
        )}
      </figure>
      <p className="key">{legend(drawing, illustration, listed)}</p>
    </>
  );
}
