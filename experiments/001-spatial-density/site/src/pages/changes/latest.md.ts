import type { APIRoute } from "astro";
import { changesIndex, indexMarkdown, week, weekMarkdown } from "../../lib/changes";

// The newest week, at an address that never changes, for agents that poll. Same text as /changes/<date>.md.
export const GET: APIRoute = () => {
  const idx = changesIndex();
  return new Response(idx.weeks[0] ? weekMarkdown(week(idx.weeks[0].snapshot_date)) : indexMarkdown(idx),
    { headers: { "Content-Type": "text/markdown; charset=utf-8" } });
};
