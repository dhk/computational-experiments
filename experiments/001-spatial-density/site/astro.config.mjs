import { defineConfig } from "astro/config";

export default defineConfig({
  site: "https://fcc-wireless.dhk.io",
  output: "static",
  trailingSlash: "ignore",
  build: { format: "directory" },
});
