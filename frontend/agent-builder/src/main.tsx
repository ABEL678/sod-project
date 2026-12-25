import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
// Стили ядра (включая базовые стили React Flow) — из пакета; тема СОД
// получает их через CSS-переменные --ab-* и классы обёртки хоста.
import '@sod/agent-builder-editor/style.css';
import { App } from './App';

const container = document.getElementById('agent-builder-root');

if (!container) {
  throw new Error('Конструктор ИИ-агентов: не найден контейнер #agent-builder-root');
}

createRoot(container).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
