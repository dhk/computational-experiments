import type { APIRoute } from "astro";
import { changesIndex } from "../lib/changes";

export const GET: APIRoute = () =>
  new Response(JSON.stringify(changesIndex(), null, 1) + "\n", { headers: { "Content-Type": "application/json; charset=utf-8" } });
