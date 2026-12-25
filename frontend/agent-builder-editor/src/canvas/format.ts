/**
 * Форматирование для панелей редактора (вынесено из EditorNotices.tsx,
 * шаг 7.16: файл с компонентом не должен экспортировать не-компоненты —
 * правило react-refresh/only-export-components).
 */

/** Человекочитаемое время (ISO → локальное); нераспознанное — как есть. */
export function formatSavedAt(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  try {
    return date.toLocaleString('ru-RU', { dateStyle: 'medium', timeStyle: 'medium' });
  } catch {
    return iso;
  }
}
