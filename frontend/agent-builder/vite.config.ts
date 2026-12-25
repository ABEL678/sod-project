import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

// Сборка острова: хешированные ассеты и manifest.json кладутся в static/agent_builder/,
// откуда их читает Django-тег vite_asset (шаг 1.7). base должен совпадать с URL статики.
export default defineConfig({
  base: '/static/agent_builder/',
  plugins: [react()],
  build: {
    outDir: '../../static/agent_builder',
    emptyOutDir: true,
    manifest: 'manifest.json',
    sourcemap: false,
  },
  test: {
    environment: 'node',
    include: ['src/**/*.test.{ts,tsx}'],
    setupFiles: ['./src/testSetup.ts'],
  },
});
