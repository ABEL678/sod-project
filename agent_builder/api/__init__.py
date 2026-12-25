"""Внутренний JSON API конструктора ИИ-агентов (/agent-builder/api/).

Волна 6: ``base`` (сессия+CSRF, права, компания из профиля), ``errors``
(единый конверт ``{code, message, issues[]}``), ``serializers`` (вход/выход),
``graphs`` и ``runs`` (тонкие вьюхи поверх ``agent_builder.services``).
"""
