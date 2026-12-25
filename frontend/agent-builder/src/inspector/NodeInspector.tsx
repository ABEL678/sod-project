/**
 * Инспектор свойств выбранного узла (волна 7, шаг 7.6).
 *
 * Поля зависят от типа узла (схема data — `agent_builder/domain/graph_schema.py`,
 * README «Доменная модель графа»). Каждое изменение уходит в reducer через
 * `onChange(patch)` (updateNodeData → dirty и история undo/redo). Ошибки
 * валидации (локальные + серверные, `node_id` + `path = data.<field>`)
 * подсвечивают конкретное поле и показывают сообщение рядом с ним.
 * Для viewer (`canWrite=false`) поля только для чтения.
 */

import { useState } from 'react';
import type { ChangeEvent, ReactNode } from 'react';
import type { ApiIssue } from '../island/api';
import { fieldIssues } from '../graph/localValidation';
import { formatHandoffsText, parseHandoffsText } from '../graph/handoffs';
import type { EditorGraphJson, EditorGraphNode, HandoffPort } from '../graph/types';
import { NODE_TYPE_LABELS } from '../schema/constants';

export interface NodeInspectorProps {
  node: EditorGraphNode;
  graph: EditorGraphJson;
  issues: readonly ApiIssue[];
  canWrite: boolean;
  onChange: (patch: Record<string, unknown>) => void;
}

interface FieldBaseProps {
  nodeId: string;
  field: string;
  label: string;
  issues: ApiIssue[];
  disabled: boolean;
}

function fieldId(nodeId: string, field: string): string {
  return `agent-field-${nodeId}-${field}`;
}

function errorId(nodeId: string, field: string): string {
  return `agent-field-error-${nodeId}-${field}`;
}

function hasError(issues: ApiIssue[]): boolean {
  return issues.some((item) => item.severity === 'error');
}

function FieldErrors({
  nodeId,
  field,
  issues,
}: {
  nodeId: string;
  field: string;
  issues: ApiIssue[];
}) {
  if (issues.length === 0) return null;
  return (
    <div className="agent-inspector__errors" id={errorId(nodeId, field)} data-testid={`field-error-${nodeId}-${field}`}>
      {issues.map((item, index) => (
        <p
          key={`${item.code}-${index}`}
          className={item.severity === 'error' ? 'agent-inspector__error' : 'agent-inspector__warning'}
        >
          {item.message}
        </p>
      ))}
    </div>
  );
}

function Wrapper({
  base,
  children,
}: {
  base: FieldBaseProps;
  children: (ids: { id: string; describedBy?: string; invalid: boolean }) => ReactNode;
}) {
  const id = fieldId(base.nodeId, base.field);
  const invalid = hasError(base.issues);
  const describedBy = base.issues.length > 0 ? errorId(base.nodeId, base.field) : undefined;
  return (
    <div className="agent-inspector__field" data-field={base.field}>
      <label htmlFor={id}>{base.label}</label>
      {children({ id, describedBy, invalid })}
      <FieldErrors nodeId={base.nodeId} field={base.field} issues={base.issues} />
    </div>
  );
}

function TextField({
  base,
  value,
  onChange,
  multiline = false,
}: {
  base: FieldBaseProps;
  value: string;
  onChange: (value: string) => void;
  multiline?: boolean;
}) {
  return (
    <Wrapper base={base}>
      {({ id, describedBy, invalid }) =>
        multiline ? (
          <textarea
            id={id}
            rows={3}
            value={value}
            disabled={base.disabled}
            aria-invalid={invalid || undefined}
            aria-describedby={describedBy}
            onChange={(event: ChangeEvent<HTMLTextAreaElement>) => onChange(event.target.value)}
          />
        ) : (
          <input
            id={id}
            type="text"
            value={value}
            disabled={base.disabled}
            aria-invalid={invalid || undefined}
            aria-describedby={describedBy}
            onChange={(event: ChangeEvent<HTMLInputElement>) => onChange(event.target.value)}
          />
        )
      }
    </Wrapper>
  );
}

function NumberField({
  base,
  value,
  onChange,
}: {
  base: FieldBaseProps;
  value: unknown;
  onChange: (value: unknown) => void;
}) {
  const text = typeof value === 'number' || typeof value === 'string' ? String(value) : '';
  return (
    <Wrapper base={base}>
      {({ id, describedBy, invalid }) => (
        <input
          id={id}
          type="text"
          inputMode="decimal"
          value={text}
          disabled={base.disabled}
          aria-invalid={invalid || undefined}
          aria-describedby={describedBy}
          onChange={(event: ChangeEvent<HTMLInputElement>) => {
            const raw = event.target.value;
            const trimmed = raw.trim();
            if (trimmed === '') {
              onChange(undefined);
              return;
            }
            const numeric = Number(trimmed);
            onChange(Number.isFinite(numeric) ? numeric : raw);
          }}
        />
      )}
    </Wrapper>
  );
}

function LinesField({
  base,
  value,
  onChange,
}: {
  base: FieldBaseProps;
  value: unknown;
  onChange: (lines: string[]) => void;
}) {
  const text = Array.isArray(value) ? value.map((item) => String(item)).join('\n') : '';
  return (
    <Wrapper base={base}>
      {({ id, describedBy, invalid }) => (
        <textarea
          id={id}
          rows={3}
          value={text}
          disabled={base.disabled}
          aria-invalid={invalid || undefined}
          aria-describedby={describedBy}
          onChange={(event: ChangeEvent<HTMLTextAreaElement>) =>
            onChange(
              event.target.value
                .split(/\r?\n/)
                .map((line) => line.trim())
                .filter((line) => line !== ''),
            )
          }
        />
      )}
    </Wrapper>
  );
}

/**
 * Handoff-порты multi-agent (шаг 7.10): текст `получатель | порт | подпись | условие`,
 * по одному порту в строке; значение пишется в `data.handoffs` массивом.
 */
function HandoffsField({
  base,
  value,
  onChange,
}: {
  base: FieldBaseProps;
  value: unknown;
  onChange: (items: HandoffPort[]) => void;
}) {
  return (
    <Wrapper base={base}>
      {({ id, describedBy, invalid }) => (
        <textarea
          id={id}
          rows={4}
          value={formatHandoffsText(value)}
          disabled={base.disabled}
          aria-invalid={invalid || undefined}
          aria-describedby={describedBy}
          onChange={(event: ChangeEvent<HTMLTextAreaElement>) =>
            onChange(parseHandoffsText(event.target.value))
          }
        />
      )}
    </Wrapper>
  );
}

function SelectField({
  base,
  value,
  options,
  onChange,
}: {
  base: FieldBaseProps;
  value: unknown;
  options: readonly { value: string; label: string }[];
  onChange: (value: string) => void;
}) {
  const current = typeof value === 'string' ? value : '';
  return (
    <Wrapper base={base}>
      {({ id, describedBy, invalid }) => (
        <select
          id={id}
          value={current}
          disabled={base.disabled}
          aria-invalid={invalid || undefined}
          aria-describedby={describedBy}
          onChange={(event: ChangeEvent<HTMLSelectElement>) => onChange(event.target.value)}
        >
          {options.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      )}
    </Wrapper>
  );
}

function CheckboxField({
  base,
  value,
  onChange,
}: {
  base: FieldBaseProps;
  value: unknown;
  onChange: (value: boolean) => void;
}) {
  const invalid = hasError(base.issues);
  const describedBy = base.issues.length > 0 ? errorId(base.nodeId, base.field) : undefined;
  return (
    <div className="agent-inspector__field agent-inspector__field--check" data-field={base.field}>
      <label className="agent-inspector__check">
        <input
          id={fieldId(base.nodeId, base.field)}
          type="checkbox"
          checked={value === true}
          disabled={base.disabled}
          aria-invalid={invalid || undefined}
          aria-describedby={describedBy}
          onChange={(event: ChangeEvent<HTMLInputElement>) => onChange(event.target.checked)}
        />
        <span>{base.label}</span>
      </label>
      <FieldErrors nodeId={base.nodeId} field={base.field} issues={base.issues} />
    </div>
  );
}

function JsonObjectField({
  base,
  value,
  onChange,
}: {
  base: FieldBaseProps;
  value: unknown;
  onChange: (value: Record<string, unknown>) => void;
}) {
  const [text, setText] = useState(() => JSON.stringify(value ?? {}, null, 2));
  const [localError, setLocalError] = useState<string | null>(null);
  const id = fieldId(base.nodeId, base.field);
  const issues = base.issues;
  const describedBy = localError || issues.length > 0 ? errorId(base.nodeId, base.field) : undefined;
  return (
    <Wrapper base={{ ...base, issues: [] }}>
      {({ invalid }) => (
        <>
          <textarea
            id={id}
            rows={5}
            value={text}
            disabled={base.disabled}
            aria-invalid={invalid || localError !== null || issues.length > 0 ? true : undefined}
            aria-describedby={describedBy}
            onChange={(event: ChangeEvent<HTMLTextAreaElement>) => {
              const next = event.target.value;
              setText(next);
              if (next.trim() === '') {
                setLocalError('Укажите JSON-объект схемы.');
                return;
              }
              try {
                const parsed: unknown = JSON.parse(next);
                if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
                  setLocalError('input_schema должен быть JSON-объектом.');
                  return;
                }
                setLocalError(null);
                onChange(parsed as Record<string, unknown>);
              } catch {
                setLocalError('input_schema должен быть корректным JSON-объектом.');
              }
            }}
          />
          {localError || issues.length > 0 ? (
            <div className="agent-inspector__errors" id={errorId(base.nodeId, base.field)} data-testid={`field-error-${base.nodeId}-${base.field}`}>
              {localError ? <p className="agent-inspector__error">{localError}</p> : null}
              {issues.map((item, index) => (
                <p
                  key={`${item.code}-${index}`}
                  className={item.severity === 'error' ? 'agent-inspector__error' : 'agent-inspector__warning'}
                >
                  {item.message}
                </p>
              ))}
            </div>
          ) : null}
        </>
      )}
    </Wrapper>
  );
}

const OPERATION_OPTIONS = [
  { value: 'read', label: 'read — чтение' },
  { value: 'write', label: 'write — запись' },
  { value: 'append', label: 'append — дополнение' },
];
const STAGE_OPTIONS = [
  { value: 'input', label: 'input — вход' },
  { value: 'output', label: 'output — выход' },
  { value: 'tool', label: 'tool — инструмент' },
];
const ACTION_OPTIONS = [
  { value: 'block', label: 'block — блокировать' },
  { value: 'mask', label: 'mask — маскировать' },
];

export function NodeInspector({ node, graph, issues, canWrite, onChange }: NodeInspectorProps) {
  const d = node.data as Record<string, unknown>;
  const disabled = !canWrite;
  const errs = (field: string) => fieldIssues(issues, graph, node.id, field);
  const base = (field: string, label: string): FieldBaseProps => ({
    nodeId: node.id,
    field,
    label,
    issues: errs(field),
    disabled,
  });
  const textValue = (value: unknown): string =>
    typeof value === 'string' ? value : value === undefined || value === null ? '' : String(value);
  const update = (patch: Record<string, unknown>) => onChange(patch);

  const outgoing = graph.edges.filter((edge) => edge.source === node.id);
  const limits = (
    <fieldset className="agent-inspector__section">
      <legend>Лимиты узла</legend>
      <NumberField base={base('max_steps', 'Макс. шагов')} value={d.max_steps} onChange={(value) => update({ max_steps: value })} />
      <NumberField base={base('max_tokens', 'Макс. токенов')} value={d.max_tokens} onChange={(value) => update({ max_tokens: value })} />
      <NumberField base={base('timeout_ms', 'Таймаут, мс')} value={d.timeout_ms} onChange={(value) => update({ timeout_ms: value })} />
      <NumberField base={base('retries', 'Повторы')} value={d.retries} onChange={(value) => update({ retries: value })} />
    </fieldset>
  );

  return (
    <form
      className="agent-inspector"
      aria-label={`Свойства узла ${node.id}`}
      data-testid="node-inspector"
      onSubmit={(event) => event.preventDefault()}
    >
      <h3 className="agent-inspector__title">
        {NODE_TYPE_LABELS[node.type]} · {node.id}
      </h3>
      {!canWrite ? <p className="agent-inspector__readonly small">Только просмотр</p> : null}

      {node.type === 'llm' ? (
        <>
          <TextField base={base('model', 'Модель')} value={textValue(d.model)} onChange={(value) => update({ model: value })} />
          <TextField base={base('prompt', 'Промпт')} value={textValue(d.prompt)} multiline onChange={(value) => update({ prompt: value })} />
          <TextField base={base('system_prompt', 'Системный промпт')} value={textValue(d.system_prompt)} multiline onChange={(value) => update({ system_prompt: value })} />
          <NumberField base={base('temperature', 'Температура')} value={d.temperature} onChange={(value) => update({ temperature: value })} />
          <LinesField base={base('tools', 'Инструменты (по одному в строке)')} value={d.tools} onChange={(lines) => update({ tools: lines })} />
          {graph.mode === 'multi-agent' ? (
            <HandoffsField
              base={base('handoffs', 'Handoff-порты (получатель | порт | подпись | условие)')}
              value={d.handoffs}
              onChange={(items) => update({ handoffs: items })}
            />
          ) : null}
          {limits}
        </>
      ) : null}

      {node.type === 'tool' ? (
        <>
          <TextField base={base('tool_name', 'Название инструмента')} value={textValue(d.tool_name)} onChange={(value) => update({ tool_name: value })} />
          <JsonObjectField
            key={node.id}
            base={base('input_schema', 'JSON-схема входа')}
            value={d.input_schema}
            onChange={(value) => update({ input_schema: value })}
          />
          <CheckboxField base={base('dangerous', 'Опасный инструмент')} value={d.dangerous} onChange={(value) => update({ dangerous: value })} />
          <CheckboxField base={base('requires_approval', 'Требует подтверждения')} value={d.requires_approval} onChange={(value) => update({ requires_approval: value })} />
          <CheckboxField base={base('idempotent', 'Идемпотентный')} value={d.idempotent} onChange={(value) => update({ idempotent: value })} />
          {limits}
        </>
      ) : null}

      {node.type === 'router' ? (
        <>
          <LinesField base={base('conditions', 'Условия (по одному в строке)')} value={d.conditions} onChange={(lines) => update({ conditions: lines })} />
          <TextField base={base('default_edge', 'Ребро по умолчанию (id)')} value={textValue(d.default_edge)} onChange={(value) => update({ default_edge: value })} />
          <div className="agent-inspector__hint" data-testid="router-outgoing">
            <p className="mb-1">Условия исходящих связей (редактируются в форме связи):</p>
            {outgoing.length === 0 ? (
              <p className="small mb-0">Исходящих связей пока нет.</p>
            ) : (
              <ul className="small mb-0">
                {outgoing.map((edge) => (
                  <li key={edge.id}>
                    {edge.id} → {edge.target}: {edge.condition ?? 'без условия'}
                  </li>
                ))}
              </ul>
            )}
          </div>
          {limits}
        </>
      ) : null}

      {node.type === 'memory' ? (
        <>
          <TextField base={base('key', 'Ключ')} value={textValue(d.key)} onChange={(value) => update({ key: value })} />
          <SelectField
            base={base('operation', 'Операция')}
            value={d.operation ?? 'read'}
            options={OPERATION_OPTIONS}
            onChange={(value) => update({ operation: value })}
          />
          {limits}
        </>
      ) : null}

      {node.type === 'guardrail' ? (
        <>
          <TextField base={base('rule', 'Правило')} value={textValue(d.rule)} multiline onChange={(value) => update({ rule: value })} />
          <LinesField base={base('rules', 'Список правил (по одному в строке)')} value={d.rules} onChange={(lines) => update({ rules: lines })} />
          <SelectField base={base('stage', 'Этап')} value={d.stage ?? 'input'} options={STAGE_OPTIONS} onChange={(value) => update({ stage: value })} />
          <SelectField base={base('action', 'Действие')} value={d.action ?? 'block'} options={ACTION_OPTIONS} onChange={(value) => update({ action: value })} />
          {limits}
        </>
      ) : null}

      {node.type === 'human-in-the-loop' ? (
        <>
          <TextField base={base('message', 'Сообщение')} value={textValue(d.message)} multiline onChange={(value) => update({ message: value })} />
          <NumberField base={base('approval_timeout_ms', 'Таймаут подтверждения, мс')} value={d.approval_timeout_ms} onChange={(value) => update({ approval_timeout_ms: value })} />
          <LinesField base={base('options', 'Варианты (по одному в строке)')} value={d.options} onChange={(lines) => update({ options: lines })} />
          {limits}
        </>
      ) : null}

      {node.type === 'start' || node.type === 'end' ? (
        <p className="agent-inspector__hint small">У этого типа узла нет дополнительных свойств.</p>
      ) : null}
    </form>
  );
}
