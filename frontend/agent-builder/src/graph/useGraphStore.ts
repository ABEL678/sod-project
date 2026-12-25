/**
 * React-хук хранилища графа: useReducer поверх чистого graphReducer.
 * Внешних стейт-библиотек нет; состояние и история живут в React-состоянии.
 */

import { useReducer } from 'react';
import type { Dispatch } from 'react';
import { createGraphState, graphReducer } from './reducer';
import type { GraphAction, GraphState } from './reducer';
import type { EditorGraphJson, GraphJson } from './types';

export interface GraphStore {
  state: GraphState;
  dispatch: Dispatch<GraphAction>;
  canUndo: boolean;
  canRedo: boolean;
}

/** Создаёт хранилище графа; начальный граф копируется и получает позиции узлов. */
export function useGraphStore(initialGraph: GraphJson | EditorGraphJson): GraphStore {
  const [state, dispatch] = useReducer(graphReducer, initialGraph, createGraphState);
  return {
    state,
    dispatch,
    canUndo: state.past.length > 0,
    canRedo: state.future.length > 0,
  };
}
