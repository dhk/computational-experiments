import type { APIRoute } from "astro";
import { meta } from "../lib/data";
import { statesMd } from "../lib/twins";

export const GET: APIRoute = () => new Response(statesMd(meta()), { headers: { "Content-Type": "text/markdown; charset=utf-8" } });
