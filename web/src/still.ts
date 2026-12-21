// `?static`: luseit draws every view at once, each a section of the page, for a copy that runs
// no script (a PR's Artifacts tab). There a link is the view's address and CSS :target opens it.
export const STATIC = new URLSearchParams(location.search).has("static");
export const viewHref = (id: string) => `#${encodeURIComponent(id)}`;
