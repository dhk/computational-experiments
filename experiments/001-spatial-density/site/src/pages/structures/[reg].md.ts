import type { APIRoute } from "astro";
import { structure, structureIds } from "../../lib/data";
import { structureMd } from "../../lib/twins";

export function getStaticPaths() {
  return structureIds().map((reg) => ({ params: { reg } }));
}
export const GET: APIRoute = ({ params }) =>
  new Response(structureMd(structure(params.reg as string)), { headers: { "Content-Type": "text/markdown; charset=utf-8" } });
