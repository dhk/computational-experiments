import type { APIRoute } from "astro";
import { changesIndex, weekFile } from "../../lib/changes";

// The newest week, at an address that never changes, for agents that poll. Same bytes as /changes/<date>.json.
export const GET: APIRoute = () => {
  const latest = changesIndex().weeks[0];
  return new Response(latest ? weekFile(latest.snapshot_date) : JSON.stringify({ format_version: 1, weeks: [] }) + "\n",
    { headers: { "Content-Type": "application/json; charset=utf-8" } });
};
