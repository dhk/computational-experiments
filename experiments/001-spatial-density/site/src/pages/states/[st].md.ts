import type { APIRoute } from "astro";
import { meta, place, stateSlug } from "../../lib/data";
import { stateMd } from "../../lib/twins";

export function getStaticPaths() {
  return meta().states.map((s) => ({ params: { st: stateSlug(s.state_code) }, props: { code: s.state_code } }));
}
export const GET: APIRoute = ({ props }) =>
  new Response(stateMd(place(props.code as string), meta()), { headers: { "Content-Type": "text/markdown; charset=utf-8" } });
