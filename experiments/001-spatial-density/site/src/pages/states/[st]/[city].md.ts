import type { APIRoute } from "astro";
import { meta, place, stateSlug } from "../../../lib/data";
import { cityMd } from "../../../lib/twins";

export function getStaticPaths() {
  return meta().states.flatMap((s) => place(s.state_code).cities.map((c) => ({
    params: { st: stateSlug(s.state_code), city: c.city_slug }, props: { code: s.state_code, slug: c.city_slug },
  })));
}
export const GET: APIRoute = ({ props }) => {
  const p = place(props.code as string);
  const c = p.cities.find((x) => x.city_slug === props.slug)!;
  return new Response(cityMd(p, c, meta()), { headers: { "Content-Type": "text/markdown; charset=utf-8" } });
};
