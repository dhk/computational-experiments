import type { APIRoute } from "astro";
import { shards } from "../../../lib/data";

export function getStaticPaths() {
  return shards().map((s) => ({ params: { key: s.key }, props: { rows: s.rows } }));
}
export const GET: APIRoute = ({ props }) => new Response(JSON.stringify(props.rows), { headers: { "Content-Type": "application/json; charset=utf-8" } });
