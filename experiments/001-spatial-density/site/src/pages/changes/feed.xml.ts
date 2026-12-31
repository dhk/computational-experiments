import type { APIRoute } from "astro";
import { atomFeed, changesIndex } from "../../lib/changes";

export const GET: APIRoute = () => new Response(atomFeed(changesIndex()), { headers: { "Content-Type": "application/atom+xml; charset=utf-8" } });
