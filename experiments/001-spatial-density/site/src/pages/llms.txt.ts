import type { APIRoute } from "astro";
import { meta, structure, structureIds } from "../lib/data";
import { llmsTxt } from "../lib/statictext";

export const GET: APIRoute = () => {
  const list = structureIds().map((id) => structure(id)).map((s) => ({ title: s.title, reg: s.registration_number }))
    .sort((a, b) => a.title.localeCompare(b.title));
  return new Response(llmsTxt(meta(), list), { headers: { "Content-Type": "text/plain; charset=utf-8" } });
};
