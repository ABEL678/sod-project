/**
 * Общая настройка Vitest + React Testing Library (волна 7, шаг 7.16).
 *
 * После холодного `npm ci` (как в CI) jsdom-окружение и React Flow
 * инициализируются заметно дольше: дефолтный таймаут waitFor/findBy (1000 мс)
 * оказывался на грани. Поднимаем общий asyncUtilTimeout до 5 с — ожидания
 * UI-обновлений не падают по времени, а реальные ошибки по-прежнему видны.
 */
import { configure } from '@testing-library/react';

configure({ asyncUtilTimeout: 5000 });
