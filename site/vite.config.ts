import { defineConfig } from "vite";

// Served from https://keivalya.github.io/mango/, so every asset path starts with /mango/.
export default defineConfig({
  base: "/mango/",
  build: {
    target: "es2022",
    assetsInlineLimit: 0,
    cssCodeSplit: false,
    chunkSizeWarningLimit: 600,
    rollupOptions: {
      output: { manualChunks: { three: ["three"] } },
    },
  },
});
