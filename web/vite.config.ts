import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// Uses "/" during local dev server (preventing Vite 6 relative-base 403 on nested /public/data/* paths)
// and "./" (or VITE_BASE_PATH) for portable Vercel / GitHub Pages static builds.
export default defineConfig(({ command }) => ({
  base: process.env.VITE_BASE_PATH || (command === "build" ? "./" : "/"),
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    host: "0.0.0.0",
  },
}));
