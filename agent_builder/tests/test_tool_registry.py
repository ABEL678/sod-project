"""Шаг 4.3: реестр встроенных инструментов."""

from __future__ import annotations

from django.test import SimpleTestCase

from agent_builder.adapters.tools import (
    BUILTIN_TOOL_NAMES,
    CalculatorTool,
    HttpRequestTool,
    SearchProjectDocumentsTool,
    ToolRegistry,
    build_default_tools,
    get_tool,
)
from agent_builder.ports.tool import Tool


class _ExtraTool(CalculatorTool):
    name = 'extra'


class ToolRegistryTests(SimpleTestCase):
    def test_default_registry_contains_builtin_tools(self):
        registry = build_default_tools()
        self.assertEqual(registry.names(), BUILTIN_TOOL_NAMES)
        self.assertEqual(
            registry.names(),
            ('calculator', 'search_project_documents', 'http_request'),
        )
        self.assertIsInstance(registry.require('calculator'), CalculatorTool)
        self.assertIsInstance(
            registry.require('search_project_documents'),
            SearchProjectDocumentsTool,
        )
        self.assertIsInstance(
            registry.require('http_request'), HttpRequestTool,
        )
        for tool in registry:
            self.assertIsInstance(tool, Tool)
        self.assertEqual(len(registry), 3)
        self.assertIn('calculator', registry)

    def test_every_tool_spec_is_declared(self):
        specs = {spec['name']: spec for spec in build_default_tools().specs()}
        self.assertEqual(set(specs), set(BUILTIN_TOOL_NAMES))
        for name, spec in specs.items():
            with self.subTest(name=name):
                self.assertTrue(spec['description'])
                self.assertEqual(spec['input_schema']['type'], 'object')
                self.assertGreater(spec['timeout_ms'], 0)
                self.assertIn('idempotent', spec)
                self.assertIn('dangerous', spec)
                self.assertIn('requires_approval', spec)
        self.assertTrue(specs['calculator']['idempotent'])
        self.assertFalse(specs['calculator']['dangerous'])
        self.assertTrue(specs['search_project_documents']['idempotent'])
        self.assertTrue(specs['http_request']['dangerous'])
        self.assertFalse(specs['http_request']['idempotent'])

    def test_context_passed_to_document_search_only(self):
        registry = build_default_tools(project_id=11, company_id=22, user='u')
        search = registry.require('search_project_documents')
        self.assertEqual(search.project_id, 11)
        self.assertEqual(search.company_id, 22)
        self.assertIsNotNone(registry.get('calculator'))
        self.assertIsNotNone(registry.get('http_request'))

    def test_registry_instances_are_isolated(self):
        first = build_default_tools(project_id=1)
        second = build_default_tools(project_id=2)
        self.assertEqual(first.require('search_project_documents').project_id, 1)
        self.assertEqual(second.require('search_project_documents').project_id, 2)
        self.assertIsNot(
            first.require('calculator'), second.require('calculator'),
        )

    def test_get_tool_by_name(self):
        tool = get_tool('calculator')
        self.assertIsInstance(tool, CalculatorTool)
        search = get_tool('search_project_documents', project_id=5,
                          company_id=6)
        self.assertEqual(search.project_id, 5)
        self.assertEqual(search.company_id, 6)
        with self.assertRaises(ValueError):
            get_tool('unknown_tool')

    def test_register_duplicate_and_empty_name(self):
        registry = build_default_tools()
        with self.assertRaises(ValueError):
            registry.register(CalculatorTool())
        with self.assertRaises(TypeError):
            registry.register(object())
        registry.register(_ExtraTool())
        with self.assertRaises(ValueError):
            registry.register(_ExtraTool())
        self.assertNotIn('unknown_tool', registry)

    def test_extra_tools_registered_after_defaults(self):
        registry = build_default_tools(extra_tools=[_ExtraTool()])
        self.assertEqual(registry.names()[-1], 'extra')
        self.assertEqual(registry.get('extra').name, 'extra')
