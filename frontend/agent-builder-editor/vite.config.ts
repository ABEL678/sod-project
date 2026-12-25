import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

// Сборка библиотеки @sod/agent-builder-editor (ESM + d.ts + CSS).
// React, React DOM и @xyflow/react — внешние peerDependencies: в бандл хоста
// они попадают один раз, из зависимостей хоста. CSS (включая стили React Flow)
// собирается в dist/editor.css и подключается хостом как
// `@sod/agent-builder-editor/style.css`.
export default defineConfig({
  plugins: [react()],
  build: {
    lib: {
      entry: 'src/index.ts',
      formats: ['es'],
      fileName: 'index',
      cssFileName: 'editor',
    },
    rollupOptions: {
      // JS-зависимости React остаются внешними (peerDependencies хоста), а их
      // CSS-файлы (стили React Flow) встраиваются в dist/editor.css — в
      // результирующем JS импортов CSS нет.
      external: (id: string) =>
        !id.endsWith('.css') &&
        (/^react(\/|$)/.test(id) || /^react-dom(\/|$)/.test(id) || /^@xyflow\/react(\/|$)/.test(id)),
    },
    sourcemap: false,
    emptyOutDir: true,
  },
  test: {
    environment: 'node',
    include: ['src/**/*.test.{ts,tsx}'],
    setupFiles: ['./src/testSetup.ts'],
  },
});
