"""Чистый домен института (S-11…S-13): правила без зависимости от Django.

Модули ``citation``, ``findings``, ``invariants`` не импортируют Django и
ORM — это проверяется архитектурным тестом ``institute.tests.test_architecture``.
"""
