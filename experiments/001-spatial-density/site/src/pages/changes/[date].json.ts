import type { APIRoute } from "astro";
import { weekDates, weekFile } from "../../lib/changes";

// The export's own file, unchanged.
export const getStaticPaths = () => weekDates().map((date) => ({ params: { date } }));
export const GET: APIRoute = ({ params }) =>
  new Response(weekFile(params.date as string), { headers: { "Content-Type": "application/json; charset=utf-8" } });
