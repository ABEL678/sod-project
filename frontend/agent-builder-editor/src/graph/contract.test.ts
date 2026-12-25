/**
 * Контрактные тесты TS-типов графа на общих JSON-примерах (волна 9, шаг 9.3).
 *
 * Читает те же файлы, что и Django-тест `agent_builder/tests/test_graph_contracts.py`:
 * `agent_builder/contracts/graph_contract.json` и
 * `agent_builder/contracts/graphs/*.json`. Расхождение TS-типов
 * (`GraphJson`/`EditorGraphJson`/`GraphSettings`) с доменной схемой ломает
 * один из тестов: метаданные `contract.ts` сверяются с общим контрактом,
 * а примеры проходят type-guard как типизированные `GraphJson`/`EditorGraphJson`.
 */

import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import {
  CONTRACT_MODES,
  CONTRACT_NODE_TYPES,
  GraphContractError,
  NODE_DATA_RULES,
  NODE_LIMIT_FIELDS,
  SETTINGS_FIELD_KINDS,
  parseEditorGraphDocument,
  parseGraphDocument,
} from './contract';
import type { EditorGraphJson, GraphJson, GraphSettings } from './types';
import {
  GRAPH_MODES,
  NODE_TYPES,
  type GraphMode,
  type NodeType,
} from '../schema/constants';

const HERE = dirname(fileURLToPath(import.meta.url));
const CONTRACTS_DIR = resolve(HERE, '../../../../agent_builder/contracts');

const FIXTURE_MODES: Record<string, GraphMode> = {
  'workflow_all_nodes.json': 'workflow',
  'agent_tool_loop.json': 'agent',
  'multi_agent_handoff.json': 'multi-agent',
};

interface ContractNodeData {
  required: string[];
  any_of?: string[][];
  fields: Record<string, string>;
}

interface GraphContract {
  schema_version: number;
  node_types: string[];
  modes: string[];
  node_limit_keys: string[];
  settings: Record<string, string>;
  node_data: Record<string, ContractNodeData>;
}

interface MutableNode {
  id: string;
  type: string;
  data: Record<string, unknown>;
  position?: { x: number; y: number };
}

interface MutableGraph {
  mode: string;
  nodes: MutableNode[];
  edges: Record<string, unknown>[];
  settings: Record<string, unknown>;
  [key: string]: unknown;
}

function readJson(...parts: string[]): unknown {
  return JSON.parse(readFileSync(resolve(CONTRACTS_DIR, ...parts), 'utf8')) as unknown;
}

function mutableFixture(name: string): MutableGraph {
  return readJson('graphs', name) as MutableGraph;
}

function nodeOf(graph: MutableGraph, type: string): MutableNode {
  const node = graph.nodes.find((item) => item.type === type);
  if (!node) throw new Error(`В фикстуре нет узла типа ${type}`);
  return node;
}

const contract = readJson('graph_contract.json') as GraphContract;

describe('контракт graph_contract.json и TS-типы', () => {
  it('типы узлов, режимы и лимитные поля совпадают', () => {
    expect(contract.schema_version).toBe(1);
    expect(contract.node_types).toEqual([...NODE_TYPES]);
    expect(contract.modes).toEqual([...GRAPH_MODES]);
    expect(CONTRACT_NODE_TYPES).toEqual([...NODE_TYPES]);
    expect(CONTRACT_MODES).toEqual([...GRAPH_MODES]);
    expect(contract.node_limit_keys).toEqual([...NODE_LIMIT_FIELDS]);
  });

  it('settings: ключи и виды значений совпадают с Record<keyof GraphSettings, ...>', () => {
    const typed: Record<keyof GraphSettings, string> = SETTINGS_FIELD_KINDS;
    expect(Object.keys(typed)).toEqual(Object.keys(contract.settings));
    expect(SETTINGS_FIELD_KINDS).toEqual(contract.settings);
  });

  it('node_data: required/any_of/fields совпадают с NODE_DATA_RULES', () => {
    const rules: Record<NodeType, (typeof NODE_DATA_RULES)[NodeType]> = NODE_DATA_RULES;
    expect(Object.keys(rules).sort()).toEqual([...NODE_TYPES].sort());
    expect(Object.keys(contract.node_data).sort()).toEqual([...NODE_TYPES].sort());
    for (const nodeType of NODE_TYPES) {
      const rule = NODE_DATA_RULES[nodeType];
      const shared = contract.node_data[nodeType];
      expect(rule.required, nodeType).toEqual(shared.required);
      expect(rule.anyOf ?? [], nodeType).toEqual(shared.any_of ?? []);
      expect(rule.fields, nodeType).toEqual(shared.fields);
    }
  });
});

describe('общие JSON-примеры графов: GraphJson и EditorGraphJson', () => {
  it('фикстуры покрывают все три режима и все типы узлов', () => {
    const modes = new Set<string>();
    const types = new Set<string>();
    let allHavePosition = true;
    for (const [name, expectedMode] of Object.entries(FIXTURE_MODES)) {
      const graph: EditorGraphJson = parseEditorGraphDocument(readJson('graphs', name));
      expect(graph.mode, name).toBe(expectedMode);
      modes.add(graph.mode);
      for (const node of graph.nodes) {
        types.add(node.type);
        allHavePosition =
          allHavePosition &&
          Number.isFinite(node.position.x) &&
          Number.isFinite(node.position.y);
      }
    }
    expect([...modes].sort()).toEqual([...GRAPH_MODES].sort());
    expect([...types].sort()).toEqual([...NODE_TYPES].sort());
    expect(allHavePosition).toBe(true);
    const workflow: EditorGraphJson = parseEditorGraphDocument(
      readJson('graphs', 'workflow_all_nodes.json'),
    );
    expect(workflow.nodes.map((node) => node.type).sort()).toEqual([...NODE_TYPES].sort());
  });

  it('каждый пример проходит type-guard как GraphJson и как EditorGraphJson', () => {
    for (const [name, mode] of Object.entries(FIXTURE_MODES)) {
      const raw = readJson('graphs', name);
      const graph: GraphJson = parseGraphDocument(raw);
      expect(graph.mode, name).toBe(mode);
      expect(graph.schema_version, name).toBe(1);
      expect(graph, name).toEqual(raw);
      const editor: EditorGraphJson = parseEditorGraphDocument(raw);
      expect(editor, name).toEqual(raw);
      expect(editor.nodes.length, name).toBe(graph.nodes.length);
      for (const node of editor.nodes) {
        expect(Number.isFinite(node.position.x), `${name}:${node.id}`).toBe(true);
        expect(Number.isFinite(node.position.y), `${name}:${node.id}`).toBe(true);
      }
    }
  });
});

describe('негативные пробы: type-guard ловит расхождение с доменной схемой', () => {
  const mutations: { name: string; mutate: (graph: MutableGraph) => void }[] = [
    {
      name: 'нет обязательного ключа settings',
      mutate: (graph) => {
        delete graph.settings.max_handoffs;
      },
    },
    {
      name: 'неизвестный ключ settings',
      mutate: (graph) => {
        graph.settings.max_loops = 1;
      },
    },
    {
      name: 'settings.max_steps не число',
      mutate: (graph) => {
        graph.settings.max_steps = '20';
      },
    },
    {
      name: 'режим вне GRAPH_MODES',
      mutate: (graph) => {
        graph.mode = 'hybrid';
      },
    },
    {
      name: 'неизвестный тип узла',
      mutate: (graph) => {
        nodeOf(graph, 'guardrail').type = 'webhook';
      },
    },
    {
      name: 'llm без prompt',
      mutate: (graph) => {
        delete nodeOf(graph, 'llm').data.prompt;
      },
    },
    {
      name: 'llm.tools не массив',
      mutate: (graph) => {
        nodeOf(graph, 'llm').data.tools = 'calculator';
      },
    },
    {
      name: 'tool.tool_name не строка',
      mutate: (graph) => {
        nodeOf(graph, 'tool').data.tool_name = 42;
      },
    },
    {
      name: 'memory.operation вне enum',
      mutate: (graph) => {
        nodeOf(graph, 'memory').data.operation = 'delete';
      },
    },
    {
      name: 'guardrail без rule/rules',
      mutate: (graph) => {
        delete nodeOf(graph, 'guardrail').data.rule;
      },
    },
    {
      name: 'human-in-the-loop без message',
      mutate: (graph) => {
        delete nodeOf(graph, 'human-in-the-loop').data.message;
      },
    },
    {
      name: 'ребро без condition',
      mutate: (graph) => {
        delete graph.edges[0].condition;
      },
    },
    {
      name: 'ребро на несуществующий узел',
      mutate: (graph) => {
        graph.edges[0].target = 'ghost';
      },
    },
    {
      name: 'router без условий перехода',
      mutate: (graph) => {
        for (const edge of graph.edges) {
          if (edge.source === 'router') edge.condition = null;
        }
      },
    },
  ];

  for (const { name, mutate } of mutations) {
    it(name, () => {
      const graph = mutableFixture('workflow_all_nodes.json');
      mutate(graph);
      expect(() => parseGraphDocument(graph)).toThrow(GraphContractError);
    });
  }

  it('position обязательна только для EditorGraphJson', () => {
    const graph = mutableFixture('workflow_all_nodes.json');
    delete graph.nodes[0].position;
    expect(() => parseGraphDocument(graph)).not.toThrow();
    expect(() => parseEditorGraphDocument(graph)).toThrow(GraphContractError);
  });
});
