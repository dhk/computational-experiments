import type { APIRoute } from "astro";
import { changesIndex, indexMarkdown } from "../lib/changes";

export const GET: APIRoute = () => new Response(indexMarkdown(changesIndex()), { headers: { "Content-Type": "text/markdown; charset=utf-8" } });
