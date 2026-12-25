/**
 * Заглушки браузерных API для компонентных тестов React Flow в jsdom:
 * ResizeObserver (измерение узлов/контейнера), DOMMatrixReadOnly (зум) и
 * геометрия элементов (offsetWidth/offsetHeight/getBoundingClientRect) — без неё
 * React Flow считает узлы неизмеренными и не рисует рёбра.
 */

const NODE_WIDTH = 180;
const NODE_HEIGHT = 64;
const HANDLE_SIZE = 12;
const VIEW_WIDTH = 900;
const VIEW_HEIGHT = 600;

class ResizeObserverStub {
  private readonly callback: ResizeObserverCallback;

  constructor(callback: ResizeObserverCallback) {
    this.callback = callback;
  }

  observe(target: Element): void {
    const entry = { target } as unknown as ResizeObserverEntry;
    this.callback([entry], this as unknown as ResizeObserver);
  }

  unobserve(): void {}

  disconnect(): void {}
}

function hasClass(element: Element, name: string): boolean {
  return typeof (element as HTMLElement).classList?.contains === 'function'
    && (element as HTMLElement).classList.contains(name);
}

function sizeOf(element: Element): { width: number; height: number } {
  if (hasClass(element, 'react-flow__node')) return { width: NODE_WIDTH, height: NODE_HEIGHT };
  if (hasClass(element, 'react-flow__handle')) return { width: HANDLE_SIZE, height: HANDLE_SIZE };
  if (
    hasClass(element, 'react-flow') ||
    hasClass(element, 'react-flow__pane') ||
    hasClass(element, 'agent-builder__canvas')
  ) {
    return { width: VIEW_WIDTH, height: VIEW_HEIGHT };
  }
  return { width: 0, height: 0 };
}

function translateOf(element: Element): { x: number; y: number } {
  const transform = (element as HTMLElement).style?.transform ?? '';
  const match = /translate\(([-\d.]+)px,\s*([-\d.]+)px\)/.exec(transform);
  return match ? { x: Number(match[1]), y: Number(match[2]) } : { x: 0, y: 0 };
}

function rectOf(element: Element): DOMRect {
  const { width, height } = sizeOf(element);
  let left = 0;
  let top = 0;
  if (hasClass(element, 'react-flow__node')) {
    ({ x: left, y: top } = translateOf(element));
  } else if (hasClass(element, 'react-flow__handle')) {
    const node = element.closest('.react-flow__node');
    if (node) {
      const origin = translateOf(node);
      left = origin.x + (hasClass(element, 'source') ? NODE_WIDTH : 0);
      top = origin.y + NODE_HEIGHT / 2;
    }
  }
  return {
    x: left,
    y: top,
    left,
    top,
    width,
    height,
    right: left + width,
    bottom: top + height,
    toJSON: () => ({}),
  } as DOMRect;
}

function defineGeometry(): void {
  const proto = HTMLElement.prototype as unknown as Record<string, unknown>;
  Object.defineProperty(proto, 'offsetWidth', {
    configurable: true,
    get(this: Element) {
      return sizeOf(this).width;
    },
  });
  Object.defineProperty(proto, 'offsetHeight', {
    configurable: true,
    get(this: Element) {
      return sizeOf(this).height;
    },
  });
  proto.getBoundingClientRect = function getBoundingClientRect(this: Element) {
    return rectOf(this);
  };
}

export function installFlowMocks(): void {
  if (typeof globalThis.ResizeObserver === 'undefined') {
    globalThis.ResizeObserver = ResizeObserverStub as unknown as typeof ResizeObserver;
  }
  const scope = globalThis as { DOMMatrixReadOnly?: unknown };
  if (typeof scope.DOMMatrixReadOnly === 'undefined') {
    scope.DOMMatrixReadOnly = class DOMMatrixReadOnlyStub {
      m22 = 1;
      a = 1;
      d = 1;
      e = 0;
      f = 0;
    };
  }
  if (typeof Element !== 'undefined' && typeof Element.prototype.scrollIntoView !== 'function') {
    Element.prototype.scrollIntoView = () => undefined;
  }
  if (typeof SVGElement !== 'undefined') {
    const svgProto = SVGElement.prototype as unknown as { getBBox?: () => DOMRect };
    if (typeof svgProto.getBBox !== 'function') {
      svgProto.getBBox = () =>
        ({ x: 0, y: 0, width: 60, height: 16, right: 60, bottom: 16, toJSON: () => ({}) }) as DOMRect;
    }
  }
  if (typeof HTMLElement !== 'undefined') defineGeometry();
  if (typeof document !== 'undefined') {
    const doc = document as unknown as { elementFromPoint?: (x: number, y: number) => Element | null };
    if (typeof doc.elementFromPoint !== 'function') {
      // Простейший hit-test по нашим геометрическим заглушкам: только порты-точки.
      doc.elementFromPoint = (x: number, y: number) => {
        for (const handle of Array.from(document.querySelectorAll('.react-flow__handle'))) {
          const rect = rectOf(handle);
          if (x >= rect.left && x <= rect.right && y >= rect.top && y <= rect.bottom) return handle;
        }
        return null;
      };
    }
  }
}
