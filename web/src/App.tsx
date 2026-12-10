import { useCallback, useEffect, useLayoutEffect, useState, type ReactNode } from "react";
import { Diagram } from "./Diagram";
import { Mark, redrawMoved } from "./Mark";
import type { FileDiff, RunPage, View } from "./types";

// One page, one run: `luseit open <run>` puts its id in the address. Without one, the newest
// run of a followed agent. Choosing a run happens in the terminal.
const RUN = new URLSearchParams(location.search).get("run") || "latest";
const api = (part = "") => `/api/runs/${encodeURIComponent(RUN)}${part}`;
// A run saved as a file (`luseit export`, LS-13): the page and its diffs are in it; no server.
const SAVED: { page: RunPage; diffs: Record<string, FileDiff> } | null = JSON.parse(
  document.getElementById("luseit-run")?.textContent || "null",
);

// #a,b,c: the trail of views opened, empty: the run itself. No transitions anywhere.
const readTrail = () => location.hash.slice(1).split(",").filter(Boolean).map(decodeURIComponent);
const href = (t: string[]) => `#${t.map(encodeURIComponent).join(",")}`;

export function App() {
  const [page, setPage] = useState<RunPage | null>(SAVED?.page ?? null);
  const [missing, setMissing] = useState(false);
  const [signedOut, setSignedOut] = useState(false);
  const [offline, setOffline] = useState(false);
  const [hash, setHash] = useState(readTrail);
  const [help, setHelp] = useState(false);

  useEffect(() => {
    if (SAVED) return;
    const source = new EventSource(api("/events"));
    source.addEventListener("run", (e) => {
      setOffline(false);
      const found: RunPage | null = JSON.parse((e as MessageEvent).data);
      setMissing(!found);
      if (found) setPage(found);
    });
    source.onerror = () => {
      setOffline(true);
      fetch("/api/health").then((r) => {
        if (r.status === 401) {
          setSignedOut(true);
          source.close();
        }
      }, () => {});
    };
    return () => source.close();
  }, []);

  useEffect(() => {
    const changed = () => setHash(readTrail());
    addEventListener("hashchange", changed);
    return () => removeEventListener("hashchange", changed);
  }, []);

  const trail = page ? hash.filter((id) => page.views[id]) : [];
  const go = useCallback((t: string[]) => { location.hash = href(t); }, []);
  const open = useCallback((id: string) => go([...readTrail(), id]), [go]);
  const back = useCallback(() => go(readTrail().slice(0, -1)), [go]);
  const at = trail[trail.length - 1];

  useEffect(() => {
    scrollTo(0, 0);
    document.querySelector<HTMLElement>("#page h1, #page h2")?.focus({ preventScroll: true });
  }, [at]);
  useLayoutEffect(redrawMoved, [page, at, offline]);

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey || (e.target as HTMLElement).matches("input, textarea")) return;
      if ((e.key === "Escape" || e.key === "q") && readTrail().length) back();
      else if (e.key === "j" || e.key === "k") {
        const items = [...document.querySelectorAll<HTMLElement>("#page a.go, #page a.need, #page .hot, #page summary, #page button")];
        const i = items.indexOf(document.activeElement as HTMLElement);
        items[i < 0 ? 0 : (i + (e.key === "j" ? 1 : items.length - 1)) % items.length]?.focus();
      } else if (e.key === "?") setHelp((h) => !h);
    };
    addEventListener("keydown", key);
    return () => removeEventListener("keydown", key);
  }, [back]);

  if (signedOut) return <main id="page"><p className="faint">Open the link luseit printed in your terminal.</p></main>;
  const link = (to: string, ...kids: ReactNode[]) => (
    <a className="go" href={href([...trail, to])} onClick={(e) => { e.preventDefault(); open(to); }}>{kids}</a>
  );
  return (
    <>
      <header className="top">
        <b>luseit</b>
        <span>{page?.agent} <button onClick={() => setHelp((h) => !h)} aria-label="Keyboard shortcuts">?</button></span>
      </header>
      <main id="page">
        {offline && <p className="faint small">Connection to luseit lost. Retrying…</p>}
        {!page ? (
          <p className="faint">{missing ? "No such run. Pick one with `luseit`." : "Loading…"}</p>
        ) : at ? (
          <ViewPage page={page} id={at} parent={trail.length > 1 ? page.views[trail[trail.length - 2]].title : page.headline}
            back={back} link={link} open={open} />
        ) : (
          <Home page={page} link={link} open={open} />
        )}
        <p className="hints">{at ? "j k move · enter open · q back" : "j k move · enter open"}</p>
      </main>
      {help && (
        <div id="help"><kbd>j k</kbd> move<br /><kbd>↵</kbd> open<br /><kbd>q</kbd> back<br /><kbd>?</kbd> close</div>
      )}
    </>
  );
}

type Link = (to: string, ...kids: ReactNode[]) => ReactNode;

// The run: what happened, what needs you, the agent's report checked, the plan, one picture.
function Home({ page: p, link, open }: { page: RunPage; link: Link; open: (id: string) => void }) {
  const live = p.run.active;
  const state = live ? "running" : p.status_text || "finished";
  const picture = p.picture ? p.views[p.picture] : null;
  return (
    <>
      <p className="meta">{[p.agent, p.harness, p.duration, state, p.checking && "checking claims…"].filter(Boolean).join(" · ")}</p>
      <h1 tabIndex={-1}>{marked(p.headline, p.marks, link)}</h1>
      {p.summary && <p className="summary">{marked(p.summary, p.marks.filter((m) => !p.headline.includes(m.text)), link)}</p>}
      {p.needs.map((n) => (
        <Mark key={n.view + n.text} kind="box" padding={[14, 0]} strokeWidth={1.4} className="need-box">
          <a className="need" href={href([n.view])} onClick={(e) => { e.preventDefault(); open(n.view); }}>
            <span className="lbl">Needs you</span>
            <span className="q">{n.text}</span>
            <span className="arrow">→</span>
          </a>
        </Mark>
      ))}
      {p.report && <p className="report">The agent's own report: {link("claims", reportText(p.report))}.</p>}
      {p.plan && <Plan plan={p.plan} link={link} />}
      {p.links.map((l) => (
        <p key={l.url} className="report">↗ {l.kind} <a className="go" href={safeUrl(l.url)} target="_blank" rel="noreferrer">{l.ref}</a></p>
      ))}
      {picture && (
        <section className="picture">
          {picture.takeaway !== p.headline && <p className="caption">{picture.takeaway}</p>}
          <Body view={picture} marks={p.marks} link={link} open={open} />
        </section>
      )}
      {!p.status && <p className="faint">{p.run.followed ? "Waiting for the first steps…" : `Run \`luseit track ${p.agent}\` to see this run.`}</p>}
      {p.lenses.length > 0 && (
        <nav className="lenses" aria-label="Read this run as">
          <span className="lbl">Read it as</span>
          {p.lenses.map(([name, id]) => <span key={id}>{link(id, name)}</span>)}
        </nav>
      )}
      {!SAVED && p.status && <p className="faint small"><a href={api("/export")} download>Save this run as a file</a></p>}
    </>
  );
}

// The model's marked phrases, each drawn by hand and opening its view. Its text stays plain text.
function marked(text: string, marks: RunPage["marks"], link: Link): ReactNode[] {
  // Each phrase where it first stands in the text, in reading order; one that overlaps another is left plain.
  const found = marks.map((m) => ({ m, at: text.indexOf(m.text) })).filter((f) => f.at >= 0).sort((a, b) => a.at - b.at);
  const out: ReactNode[] = [];
  let from = 0;
  for (const { m, at } of found) {
    if (at < from) continue;
    const kind = m.kind === "strike" ? "strike-through" : m.kind;
    const extra = m.kind === "circle" ? { padding: [2, 8] as [number, number], iterations: 1 }
      : m.kind === "bracket" ? { brackets: ["left", "right"] as ("left" | "right")[], padding: 4 } : {};
    out.push(text.slice(from, at), <span key={m.text} className="marked">{link(m.view, <Mark kind={kind} {...extra}>{m.text}</Mark>)}</span>);
    from = at + m.text.length;
  }
  return [...out, text.slice(from)];
}

function reportText(r: NonNullable<RunPage["report"]>): string {
  const n = (k: number, one: string, many: string) => k > 0 && `${k} ${k > 1 ? many : one}`;
  const parts = [
    r.hold > 0 && `${r.hold} hold`,
    n(r.wrong, "is wrong", "are wrong"),
    n(r.open, "can't be checked", "can't be checked"),
    n(r.unsaid, "was never said", "were never said"),
  ].filter(Boolean) as string[];
  return parts.join(", ").replace(/, ([^,]*)$/, " and $1") || "nothing to check";
}

function Plan({ plan, link }: { plan: NonNullable<RunPage["plan"]>; link: Link }) {
  const done = plan.steps.filter((s) => s.done).length;
  const odd = plan.steps.filter((s) => s.note).length;
  return (
    <details className="plan">
      <summary>The plan: {done} of {plan.steps.length} steps done{odd ? `, ${odd} not shown in the log` : ""}.</summary>
      <ol>
        {plan.steps.map((s, i) => (
          <li key={i} className={s.done ? "" : "faint"}>
            {s.view ? link(s.view, s.text) : s.text}
            {s.note && <span className="ev">{s.note}</span>}
          </li>
        ))}
      </ol>
    </details>
  );
}

// A view: one thing, full attention.
function ViewPage({ page, id, parent, back, link, open }: {
  page: RunPage; id: string; parent: string; back: () => void; link: Link; open: (id: string) => void;
}) {
  const view = page.views[id];
  const refs = (view.refs ?? []).filter((r) => page.facts[r]);
  return (
    <>
      <a href="#" className="back" onClick={(e) => { e.preventDefault(); back(); }}>← {parent}</a>
      <h2 tabIndex={-1}>{view.title}</h2>
      <p className="takeaway">{view.takeaway}</p>
      <Body view={view} marks={page.marks} link={link} open={open} />
      {!!view.next?.length && (
        <nav className="next">
          <span className="lbl">Go deeper</span>
          {view.next.filter(([, to]) => page.views[to]).map(([label, to]) => <span key={to}>{link(to, label, " →")}</span>)}
        </nav>
      )}
      {refs.length > 0 && (
        <details className="facts">
          <summary>Based on {refs.length} verified fact{refs.length > 1 ? "s" : ""}</summary>
          <ul>{refs.map((r) => <li key={r}><span className="lbl">{page.facts[r][0].replace(/_/g, " ")}</span>{page.facts[r][1]}</li>)}</ul>
        </details>
      )}
    </>
  );
}

function Body({ view: v, marks, link, open }: { view: View; marks: RunPage["marks"]; link: Link; open: (id: string) => void }) {
  switch (v.kind) {
    case "diagram":
      return <Diagram drawing={v.drawing} title={v.title} illustration={v.illustration} open={open} />;
    case "diff":
      return <Diff file={v.file} binary={v.binary} />;
    case "test":
      return <p className="big">{v.passed ? "Passed" : "Did not pass"}</p>;
    case "where":
      return (
        <ul className="plain files">
          {v.files.map((f) => <li key={f.path}>{link(f.view, <span className="mono">{f.path}</span>, <span className="ev">{f.gist} · {f.stat}</span>)}</li>)}
        </ul>
      );
    case "claims":
      return (
        <ul className="claims">
          {v.rows.map((r, i) => (
            <li key={i}>
              <span className="said">
                {r.tone === "bad" ? <Mark kind="strike-through" strokeWidth={1.6}>{r.said}</Mark>
                  : r.tone === "unsaid" ? <Mark kind="bracket" brackets={["left"]} padding={6}>{r.said}</Mark>
                  : r.tone === "ok" ? <Mark kind="underline">{r.said}</Mark>
                  : r.said}
              </span>
              <span className="ev">{r.tone === "unsaid" ? "Never said." : r.tone === "open" ? `Can't be checked. ${r.ev}` : r.ev}</span>
            </li>
          ))}
        </ul>
      );
    case "impact":
      return (
        <ul className="plain">
          {v.rows.map((r, i) => <li key={i}><span className="lbl">{r.area}</span><span>{marked(r.text, marks, link)}</span></li>)}
        </ul>
      );
    case "brief":
      return (
        <dl className="brief">
          {v.tiles.map(([k, text, tone, to]) => {
            const t = tone === "warn" ? <Mark kind="circle" padding={6}>{text}</Mark> : text;
            return [<dt key={`${k}t`}>{k}</dt>, <dd key={`${k}d`}>{to ? link(to, t) : t}</dd>];
          })}
        </dl>
      );
    case "decision":
      return (
        <>
          <p className="question">{marked(v.question, marks, link)}</p>
          {v.context.length > 0 && <div className="context">{v.context.map((c, i) => <p key={i}>{c}</p>)}</div>}
          {v.options.map((o, i) => (
            <section key={i} className="option">
              <p className="opt"><span>{String.fromCharCode(65 + i)}</span>{o.label}</p>
              <p>{o.effect}</p>
              {o.instr && <Copy text={o.instr} />}
            </section>
          ))}
          <p className="faint small">luseit never acts on the agent. Copy an instruction and send it yourself.</p>
        </>
      );
  }
}

function Copy({ text }: { text: string }) {
  const [done, setDone] = useState(false);
  return (
    <button className="copy" onClick={() => navigator.clipboard.writeText(text).then(() => setDone(true), () => {})}>
      {done ? "Copied — paste it to the agent" : "Copy instruction"}
    </button>
  );
}

// A file's diff is not in the run's data: it is asked for when its view opens.
function Diff({ file, binary }: { file: string; binary: boolean }) {
  const [diff, setDiff] = useState<FileDiff | null>(null);
  useEffect(() => {
    if (binary) return;
    if (SAVED) return setDiff(SAVED.diffs[file] ?? { path: file, lines: [], cut: 0 });
    fetch(api(`/diff?${new URLSearchParams({ path: file })}`))
      .then((r) => (r.ok ? r.json() : null))
      .then(setDiff, () => {});
  }, [file, binary]);
  if (binary) return <p className="faint">A binary file: no lines to show.</p>;
  if (!diff) return <p className="faint">…</p>;
  let n = 0;
  return (
    <pre className="code">
      {diff.lines.map(([mark, text], i) => {
        const head = mark === " " && /^@@ -\d+(?:,\d+)? \+(\d+)/.exec(text);
        if (head) {
          n = Number(head[1]);
          return <span key={i} className="ln hunk-head">{text}</span>;
        }
        const t = mark === "+" ? "add" : mark === "-" ? "del" : "";
        const pad = text.match(/^\s*/)![0];
        return (
          <span key={i} className={`ln ${t}`}>
            <i>{t === "del" ? "" : n++}</i><b>{t === "add" ? "+" : t === "del" ? "−" : ""}</b>{pad}<s>{text.slice(pad.length)}</s>
          </span>
        );
      })}
      {diff.cut > 0 && <span className="ln faint">… {diff.cut} more lines</span>}
    </pre>
  );
}

// A link from the agent's output: only http(s) may become a live link.
function safeUrl(url: string): string | undefined {
  return /^https?:\/\//i.test(url) ? url : undefined;
}
