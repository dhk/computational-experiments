import type { APIRoute } from "astro";
import { csvFile, weekDates } from "../../../lib/changes";

// The export's own CSV, unchanged: every row for the week.
export const getStaticPaths = () => weekDates("licences").map((date) => ({ params: { date } }));
export const GET: APIRoute = ({ params }) =>
  new Response(csvFile(params.date as string, "licences") as string, { headers: { "Content-Type": "text/csv; charset=utf-8" } });
