"""Конструкторы тестовых графов для доменных тестов валидации."""


def node(node_id, node_type, **data):
    return {'id': node_id, 'type': node_type, 'data': dict(data)}


def edge(edge_id, source, target, condition=None, label=None):
    item = {'id': edge_id, 'source': source, 'target': target}
    if condition is not None:
        item['condition'] = condition
    if label is not None:
        item['label'] = label
    return item


def valid_settings(**overrides):
    settings = {
        'max_steps': 20,
        'max_tokens': 100_000,
        'timeout_ms': 60_000,
        'retries': 1,
        'max_handoffs': 5,
    }
    settings.update(overrides)
    return settings


def make_graph(nodes, edges, *, mode='workflow', settings=None, name='Тестовый граф',
               schema_version=1, graph_id='g-test'):
    return {
        'schema_version': schema_version,
        'id': graph_id,
        'name': name,
        'mode': mode,
        'nodes': nodes,
        'edges': edges,
        'settings': valid_settings() if settings is None else settings,
    }


def llm_node(node_id='llm_1', **overrides):
    data = {'model': 'gigachat', 'prompt': 'Ответь на вопрос пользователя'}
    data.update(overrides)
    return node(node_id, 'llm', **data)


def tool_node(node_id='tool_1', **overrides):
    data = {'tool_name': 'calculator', 'input_schema': {'type': 'object'}}
    data.update(overrides)
    return node(node_id, 'tool', **data)


def linear_graph():
    """Валидный линейный граф: start → llm → end."""
    return make_graph(
        [node('start_1', 'start'), llm_node(), node('end_1', 'end')],
        [edge('e1', 'start_1', 'llm_1'), edge('e2', 'llm_1', 'end_1')],
    )


def codes(issues):
    return [item.code for item in issues]
