// Runs at container start, before the Next.js server. Copies every NEXT_PUBLIC_*
// variable of the container into public/env.js, which the browser loads before
// the app (see lib/runtimeEnv.ts). One image, any customer: change .env, restart.
import { writeFileSync } from "node:fs";

const env = {};
for (const [key, value] of Object.entries(process.env)) {
  if (key.startsWith("NEXT_PUBLIC_") && value !== undefined && value !== "") env[key] = value;
}
// Behind the reverse proxy the API lives on the same domain under /api.
if (!env.NEXT_PUBLIC_API_URL) env.NEXT_PUBLIC_API_URL = "/api";

// JSON is valid JS; escape "<" so no value can ever close a script context.
const body = JSON.stringify(env).replace(/</g, "\\u003c");
writeFileSync(new URL("./public/env.js", import.meta.url), `window.__ENV = ${body};\n`);
console.log(`env.js written with: ${Object.keys(env).sort().join(", ")}`);
