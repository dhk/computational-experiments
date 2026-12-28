import type { APIRoute } from "astro";
import { structure, structureIds } from "../../../lib/data";
import { structureJson } from "../../../lib/twins";

export function getStaticPaths() {
  return structureIds().map((reg) => ({ params: { reg } }));
}
export const GET: APIRoute = ({ params }) =>
  new Response(JSON.stringify(structureJson(structure(params.reg as string)), null, 1) + "\n", { headers: { "Content-Type": "application/json; charset=utf-8" } });
