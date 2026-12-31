import type { APIRoute } from "astro";
import { week, weekDates, weekMarkdown } from "../../lib/changes";

export const getStaticPaths = () => weekDates().map((date) => ({ params: { date } }));
export const GET: APIRoute = ({ params }) =>
  new Response(weekMarkdown(week(params.date as string)), { headers: { "Content-Type": "text/markdown; charset=utf-8" } });
