import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

// Slice 4b: dev-only. Slice 4c will move this build to S3 + CloudFront.
// We deliberately KEEP the dev origin (http://localhost:5173) as the only
// CORS-allowed origin in infra/template.yaml until then.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    strictPort: true,
  },
  // The SPA's tests (W10 PR 2). Run mode only (`npm test` is `vitest run`): no browser
  // mode, no UI, no API server, no watch. jsdom applies no print media, so the print
  // rule is checked as text; a real print preview is on the W11 live-check list.
  test: {
    environment: 'jsdom',
    css: true,          // the print rule is read as text by gate.test.tsx (`styles.css?raw`)
    include: ['src/**/*.test.{ts,tsx}'],
    setupFiles: ['./src/test/setup.ts'],
    restoreMocks: true,
    unstubGlobals: true,
  },
});
