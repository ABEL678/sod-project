import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import '@xyflow/react/dist/style.css';
import { App } from './App';
import './index.css';

const container = document.getElementById('agent-builder-root');

if (!container) {
  throw new Error('Конструктор ИИ-агентов: не найден контейнер #agent-builder-root');
}

createRoot(container).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
