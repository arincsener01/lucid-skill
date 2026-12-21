import { Fragment, useCallback, useEffect, useLayoutEffect, useState, type ReactNode } from "react";
import { Diagram } from "./Diagram";
import { Mark, redrawMoved } from "./Mark";
import { STATIC, viewHref } from "./still";
import type { FileDiff, RunPage, Shot, View } from "./types";
import { t, useWords } from "./words";

// One run, saved in the page itself by `luseit report`: the page and its diffs; no server.
const SAVED: { page: RunPage; diffs: Record<string, FileDiff> } | null = JSON.parse(
  document.getElementById("luseit-run")?.textContent || "null",
);
useWords(SAVED?.page.ui);
if (SAVED?.page.language) document.documentElement.lang = SAVED.page.language;

// #a,b,c: the trail of views opened, empty: the run itself. No transitions anywhere.
const readTrail = () => location.hash.slice(1).split(",").filter(Boolean).map(decodeURIComponent);
const href = (t: string[]) => `#${t.map(encodeURIComponent).join(",")}`;

export function App() {
  const page = SAVED?.page ?? null;
  const [hash, setHash] = useState(readTrail);
  const [help, setHelp] = useState(false);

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
  useLayoutEffect(redrawMoved, [at]);

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey || (e.target as HTMLElement).matches("input, textarea") || document.querySelector("dialog[open]")) return;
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

  const link = (to: string, ...kids: ReactNode[]) => STATIC
    ? <a className="go" href={viewHref(to)}>{kids}</a>
    : <a className="go" href={href([...trail, to])} onClick={(e) => { e.preventDefault(); open(to); }}>{kids}</a>;
  if (STATIC && page) return <Still page={page} link={link} open={open} />;
  return (
    <>
      <header className="top">
        <b>luseit</b>
        <span>{page?.agent} <button onClick={() => setHelp((h) => !h)} aria-label={t("shortcuts")}>?</button></span>
      </header>
      <main id="page">
        {!page ? (
          <p className="faint">{t("no_run")}</p>
        ) : at ? (
          <ViewPage key={at} page={page} id={at}
            parent={trail.length > 1 ? page.views[trail[trail.length - 2]].title : page.headline}
            back={href(trail.slice(0, -1))} link={link} open={open} />
        ) : (
          <Home page={page} link={link} open={open} />
        )}
        <p className="hints">{t(at ? "keys.view" : "keys.home")}</p>
      </main>
      {help && (
        <div id="help"><kbd>j k</kbd> {t("key.move")}<br /><kbd>↵</kbd> {t("key.open")}<br /><kbd>q</kbd> {t("key.back")}<br /><kbd>?</kbd> {t("key.close")}</div>
      )}
    </>
  );
}

type Link = (to: string, ...kids: ReactNode[]) => ReactNode;

// Every view drawn at once, each in its own section; luseit hides all but the one addressed.
function Still({ page, link, open }: { page: RunPage; link: Link; open: (id: string) => void }) {
  return (
    <>
      <header className="top"><b>luseit</b><span>{page.agent}</span></header>
      <main id="page">
        <section id="luseit-home" className="v"><Home page={page} link={link} open={open} /></section>
        {Object.keys(page.views).map((id) => (
          <section key={id} id={id} className="v">
            <ViewPage page={page} id={id} parent={page.headline} back="#" link={link} open={open} />
          </section>
        ))}
      </main>
    </>
  );
}

// The run: what happened, why and the result, your decision, what was not checked, the plan, one picture.
function Home({ page: p, link, open }: { page: RunPage; link: Link; open: (id: string) => void }) {
  const live = p.run.active;
  const state = live ? t("running") : p.status_text || t("finished");
  const below = p.marks.filter((m) => !p.headline.includes(m.text)); // not drawn twice
  const picture = p.picture ? p.views[p.picture] : null;
  const impact = p.views.impact;
  return (
    <>
      <p className="meta">
        {[p.agent, p.harness, p.duration, state].filter(Boolean).join(" · ")}
        {p.proof && <> · {p.views["history:run"] ? link("history:run", p.proof) : p.proof}</>}
        {p.cost && <> · <span title={t("cost.note")}>{p.cost}</span></>}
      </p>
      <h1 tabIndex={-1}>{marked(p.headline, p.marks, link)}</h1>
      {(p.why || p.result || !!p.done?.length) && (
        <dl className="rows">
          {p.why && <><dt className="lbl">{t("why")}</dt><dd>{marked(p.why, below, link)}</dd></>}
          {p.result && <><dt className="lbl">{t("result")}</dt><dd>{marked(p.result, below, link)}</dd></>}
          {p.done?.map((d) => <Fragment key={d}><dt className="lbl">{t("done")}</dt><dd>{d}</dd></Fragment>)}
        </dl>
      )}
      {impact?.kind === "impact" && (
        <p className="impact-link">
          {link("impact", `${impact.title} →`)}
          <span className="faint">
            {t("impact.rows", { n: impact.rows.length })}
            {impact.rows.some((r) => r.shots?.some((s) => s.src)) && ` · ${t("impact.shots")}`}
          </span>
        </p>
      )}
      {p.needs.map((n) => (
        <Mark key={n.view + n.text} kind="box" padding={[14, 0]} strokeWidth={1.4} className="need-box">
          <a className="need" href={STATIC ? viewHref(n.view) : href([n.view])} onClick={(e) => { e.preventDefault(); open(n.view); }}>
            <span className="lbl">{t("decision")}</span>
            <span className="q">{n.text}</span>
            <span className="arrow">→</span>
          </a>
        </Mark>
      ))}
      {p.report && <p className="report">{t("not_checked")}: {link("claims", t("assumptions", { n: p.report.unsaid }))}</p>}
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
      {p.lenses.length > 0 && (
        <nav className="lenses" aria-label={t("read_as")}>
          <span className="lbl">{t("read_as")}</span>
          {p.lenses.map(([name, id]) => <span key={id}>{link(id, name)}</span>)}
        </nav>
      )}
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

function Plan({ plan, link }: { plan: NonNullable<RunPage["plan"]>; link: Link }) {
  const done = plan.steps.filter((s) => s.done).length;
  const odd = plan.steps.filter((s) => s.note).length;
  return (
    <details className="plan">
      <summary>{t("plan", { done, n: plan.steps.length })}{odd ? t("plan.odd", { n: odd }) : ""}.</summary>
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
  page: RunPage; id: string; parent: string; back: string; link: Link; open: (id: string) => void;
}) {
  const view = page.views[id];
  const refs = (view.refs ?? []).filter((r) => page.facts[r]);
  return (
    <>
      <a href={back} className="back">← {parent}</a>
      <h2 tabIndex={-1}>{view.title}</h2>
      <p className="takeaway">{view.takeaway}</p>
      <Body view={view} marks={page.marks} link={link} open={open} />
      {!!view.next?.length && (
        <nav className="next">
          <span className="lbl">{t("go_deeper")}</span>
          {view.next.filter(([, to]) => page.views[to]).map(([label, to]) => <span key={to}>{link(to, label, " →")}</span>)}
        </nav>
      )}
      {refs.length > 0 && (
        <details className="facts">
          <summary>{t("facts", { n: refs.length })}</summary>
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
      return <Diff view={v} link={link} />;
    case "test":
      return <p className="big">{v.check && <>{v.check} · </>}{v.status === "unknown" ? t("check.unknown") : t(v.passed ? "passed" : "not_passed")}</p>;
    case "history":
      return (
        <>
          <ul className="plain history">
            {v.rows.map((r) => (
              <li key={r.ref}>
                <span className="lbl">{r.label}</span>
                <div>
                  {r.view ? link(r.view, r.title, " →") : r.title}
                  {r.detail && <span className="ev">{r.detail}</span>}
                  {!!r.next?.length && (
                    <div className="row-next">
                      {r.next.map(([label, target]) => <span key={target}>{link(target, label, " →")}</span>)}
                    </div>
                  )}
                </div>
              </li>
            ))}
          </ul>
          <p className="lbl">{t("history.scope")}</p>
          <p className="small faint">{v.scope}</p>
        </>
      );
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
              <span className="ev">{r.tone === "unsaid" ? t("unsaid") : r.tone === "open" ? `${t("cannot_check")} ${r.ev}` : r.ev}</span>
            </li>
          ))}
        </ul>
      );
    case "impact":
      return (
        <>
          <ul className="plain">
            {v.rows.map((r, i) => {
              const next = r.next?.filter(([, to]) => SAVED?.page.views[to]) ?? [];
              return (
                <li key={i}>
                  <span className="lbl">{r.area}</span>
                  <div>
                    {marked(r.text, marks, link)}{!!r.shots?.length && <Shots shots={r.shots} />}
                    {next.length > 0 && (
                      <div className="row-next">
                        {next.map(([label, to]) => <span key={to}>{link(to, label, " →")}</span>)}
                      </div>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
          {v.drawing && (
            <section className="inside">
              <p className="lbl">{t("inside")}</p>
              <Diagram drawing={v.drawing} title={v.title} illustration={v.illustration ?? ""} open={open} />
            </section>
          )}
        </>
      );
    case "decision":
      return (
        <>
          <p className="question">{marked(v.question, marks, link)}</p>
          {v.command && <pre className="cmd" aria-label={t("command")}>{v.command}</pre>}
          {v.options.map((o, i) => (
            <section key={i} className="option">
              <p className="opt"><span>{String.fromCharCode(65 + i)}</span>{o.label}</p>
              <p>{o.effect}</p>
              {o.instr && (STATIC ? <pre className="cmd">{o.instr}</pre> : <Copy text={o.instr} />)}
            </section>
          ))}
          <p className="faint small">{t("never_acts")}</p>
        </>
      );
  }
}

function Copy({ text }: { text: string }) {
  const [done, setDone] = useState(false);
  return (
    <button className="copy" onClick={() => navigator.clipboard.writeText(text).then(() => setDone(true), () => {})}>
      {t(done ? "copied" : "copy")}
    </button>
  );
}

// Before / after screenshots side by side; a click shows one at full size, Esc closes it.
function Shots({ shots }: { shots: Shot[] }) {
  const [big, setBig] = useState<Shot | null>(null);
  const ref = useCallback((d: HTMLDialogElement | null) => { if (d && !d.open) d.showModal(); }, []);
  return (
    <span className="shots">
      {shots.map((s) => (
        <figure key={s.label}>
          <span className="lbl">{s.label}</span>
          {s.src && STATIC
            ? <img src={s.src} alt={`${s.label}: ${s.caption}`} />
            : s.src
            ? <button className="shot" onClick={() => setBig(s)}><img src={s.src} alt={`${s.label}: ${s.caption}`} /></button>
            : <span className="shot none">{s.caption}</span>}
          {s.src && <figcaption>{s.caption}</figcaption>}
        </figure>
      ))}
      {big && (
        <dialog ref={ref} className="shot-big" onClose={() => setBig(null)} onClick={() => setBig(null)}>
          <img src={big.src} alt={`${big.label}: ${big.caption}`} />
          <button className="close" onClick={() => setBig(null)}>{t("shot.close")}</button>
        </dialog>
      )}
    </span>
  );
}

// A file's diff, saved next to the run's data in the page. A block with a note opens it below.
function Diff({ view, link }: { view: Extract<View, { kind: "diff" }>; link: Link }) {
  const { file, binary, focus } = view;
  const [shown, setShown] = useState<Record<number, boolean>>({});
  if (binary) return <p className="faint">{t("binary")}</p>;
  const diff = SAVED?.diffs[file] ?? { path: file, lines: [], cut: 0 };
  const lines = diff.lines;
  const range = focus ? diff.hunks?.[focus] : undefined;
  const expanded = (b: number) => STATIC || (shown[b] ?? !!range); // no script to open a note
  const toggle = (b: number) => setShown((s) => ({ ...s, [b]: !(s[b] ?? !!range) }));
  let n = 0;
  let block = -1;
  return (
    <pre className="code">
      {view.unavailable && <span className="ln faint">{t("focus_missing")}</span>}
      {lines.map(([mark, text], i) => {
        if (range && i >= range.end) return null;
        const hidden = range && i < range.start;
        const head = mark === " " && /^@@ -\d+(?:,\d+)? \+(\d+)/.exec(text);
        if (head) {
          n = Number(head[1]);
          if (hidden) return null;
          return <span key={i} className="ln hunk-head">{text}</span>;
        }
        const kind = mark === "+" ? "add" : mark === "-" ? "del" : "";
        const starts = kind && (i === 0 || lines[i - 1][0] === " ");
        if (starts) block++;
        if (hidden) return null;
        const b = block;
        const note = kind ? diff.notes?.[b] : undefined;
        const ends = note && (i === lines.length - 1 || lines[i + 1][0] === " ");
        const pad = text.match(/^\s*/)![0];
        return (
          <Fragment key={i}>
            <span className={`ln ${kind}${note ? " noted" : ""}${note && expanded(b) ? " open" : ""}`}
              {...(note && { onClick: () => toggle(b) })}>
              <i>{kind === "del" ? "" : n++}</i><b>{kind === "add" ? "+" : kind === "del" ? "−" : ""}</b>{pad}<s>{text.slice(pad.length)}</s>
            </span>
            {ends && !STATIC && (
              <button className="note-toggle" aria-expanded={expanded(b)} onClick={() => toggle(b)}>
                {expanded(b) ? "▾" : "▸"} {t("note.open")}
              </button>
            )}
            {ends && expanded(b) && (
              <span className="block-note">
                <span className="row"><span className="lbl">{t("note.what")}</span><span>{note.what}</span></span>
                {note.why && (
                  <span className="row"><span className="lbl">{t("note.why")}</span>
                    <span>{note.why} <span className="faint">({t("note.unchecked")})</span></span></span>
                )}
                {(note.history || note.test) && (
                  <span className="row"><span className="lbl">{t("note.proof")}</span><span>{link(note.history || note.test, note.history ? t("history.evidence") : t("note.test"), " →")}</span></span>
                )}
              </span>
            )}
          </Fragment>
        );
      })}
      {range?.truncated && <span className="ln faint">{t("focus_cut")}</span>}
      {!range && diff.cut > 0 && <span className="ln faint">{t("more_lines", { n: diff.cut })}</span>}
    </pre>
  );
}

// A link from the agent's output: only http(s) may become a live link.
function safeUrl(url: string): string | undefined {
  return /^https?:\/\//i.test(url) ? url : undefined;
}
