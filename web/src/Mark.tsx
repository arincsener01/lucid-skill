import { useLayoutEffect, useRef, type ReactNode } from "react";
import { annotate } from "rough-notation";
import type { RoughAnnotation, RoughAnnotationConfig } from "rough-notation/lib/model";
import { INK, PAPER, mix } from "./theme";

// One meaning per mark: underline = proof, circle = look at this, strike-through = not true,
// bracket = never said, box = your decision.
type Kind = "underline" | "circle" | "strike-through" | "bracket" | "box";

// Drawn marks sit at the text's place when drawn; when the text moves (a live update above it),
// only the moved ones are drawn again. rough-notation redraws them on a resize itself.
const drawn = new Map<RoughAnnotation, { el: HTMLElement; at: string }>();
const place = (el: HTMLElement) => {
  const r = el.getBoundingClientRect();
  return `${r.left + scrollX},${r.top + scrollY},${r.width},${r.height}`;
};
export function redrawMoved(): void {
  for (const [a, d] of drawn) {
    const at = place(d.el);
    if (at === d.at) continue;
    d.at = at;
    a.hide();
    a.show();
  }
}

export function Mark({ kind, children, className, ...o }: { kind: Kind; children: ReactNode; className?: string } & Partial<RoughAnnotationConfig>) {
  const el = useRef<HTMLSpanElement>(null);
  const text = typeof children === "string" ? children : ""; // other children: remount it with a key
  useLayoutEffect(() => {
    const span = el.current;
    if (!span) return;
    let a: RoughAnnotation | undefined;
    // Fonts move the text: draw once they are in.
    let gone = false;
    document.fonts.ready.then(() => {
      if (gone) return;
      const base: RoughAnnotationConfig = { type: kind, color: INK, strokeWidth: 1.3, padding: 3, animate: false, multiline: true, ...o };
      // a circle round a phrase that wraps onto two lines turns into a blob: a light wash instead
      const cfg: RoughAnnotationConfig = kind === "circle" && span.getClientRects().length > 1
        ? { ...base, type: "highlight", color: mix(INK, PAPER, 0.16), padding: 1 }
        : base;
      a = annotate(span, cfg);
      a.show();
      drawn.set(a, { el: span, at: place(span) });
    });
    return () => {
      gone = true;
      if (a) {
        drawn.delete(a);
        a.remove();
      }
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [kind, text]);
  return <span ref={el} className={className}>{children}</span>;
}
