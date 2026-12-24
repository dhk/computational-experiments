import type { APIRoute } from "astro";
import { meta } from "../lib/data";
import { forAgentsMd } from "../lib/statictext";

export const GET: APIRoute = () => new Response(forAgentsMd(meta()), { headers: { "Content-Type": "text/markdown; charset=utf-8" } });
