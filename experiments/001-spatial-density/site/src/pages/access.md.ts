import type { APIRoute } from "astro";
import { meta } from "../lib/data";
import { accessMd } from "../lib/statictext";

export const GET: APIRoute = () => new Response(accessMd(meta()), { headers: { "Content-Type": "text/markdown; charset=utf-8" } });
