// ESLint flat config острова конструктора ИИ-агентов (волна 7, шаг 7.16).
//
// Область: только frontend/agent-builder (React-остров, ADR 0001).
// Правила: eslint recommended + typescript-eslint recommended (без type-aware —
// быстрый lint без отдельного tsconfig-проекта), react-hooks (rules-of-hooks,
// exhaustive-deps и правила React Compiler из recommended) — для src/**;
// react-refresh (only-export-components) — только для src/**, т.к. e2e и
// конфиги не участвуют в HMR. Тесты и e2e линтуются теми же правилами, глобалы
// node/browser добавлены явно.
import js from '@eslint/js';
import globals from 'globals';
import reactHooks from 'eslint-plugin-react-hooks';
import reactRefresh from 'eslint-plugin-react-refresh';
import tseslint from 'typescript-eslint';

export default tseslint.config(
  {
    ignores: [
      'node_modules/**',
      'test-results/**',
      'playwright-report/**',
      '../../static/agent_builder/**',
    ],
  },
  {
    files: ['**/*.{js,mjs,ts,tsx}'],
    extends: [js.configs.recommended, ...tseslint.configs.recommended],
    languageOptions: {
      ecmaVersion: 2022,
      sourceType: 'module',
      globals: {
        ...globals.browser,
        ...globals.node,
      },
    },
    rules: {
      '@typescript-eslint/no-unused-vars': [
        'error',
        { argsIgnorePattern: '^_', varsIgnorePattern: '^_', caughtErrorsIgnorePattern: '^_' },
      ],
    },
  },
  {
    files: ['src/**/*.{ts,tsx}'],
    extends: [reactHooks.configs.flat.recommended, reactRefresh.configs.vite],
  },
);
