import type { APIRoute } from "astro";
import { meta } from "../lib/data";

export const GET: APIRoute = () => new Response(JSON.stringify(meta(), null, 1) + "\n", { headers: { "Content-Type": "application/json; charset=utf-8" } });
