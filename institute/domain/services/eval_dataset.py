"""S-35a: загрузка и проверка замороженного оценочного набора по eval_ref.

Каталог наборов настраивается ``settings.INSTITUTE_EVAL_CATALOG_DIR`` или
параметром ``catalog_dir``. Формат ``eval_ref`` — безопасный ключ каталога
``^[A-Za-z0-9][A-Za-z0-9._-]{1,127}$`` (например ``sod.review-reconcile.v0``);
путь/двоеточие/``..`` запрещены. Набор лежит в ``<catalog>/<eval_ref>/``::

    manifest.json        — mpi.eval_manifest.v1 (версия, frozen, SHA-256 файлов)
    cases.jsonl          — входы кейсов (case_id, inputs, holdout, trap_flags)
    reference.jsonl      — эталон и baseline-данные по кейсам (запечатан)
    holdout_manifest.json— закрытая контрольная часть (mpi.eval_holdout.v1)
    thresholds.json      — предрегистрированные метрики/пороги (mpi.eval_thresholds.v1)

Любая нецелостность (нет набора, подмена SHA-256, пропуск/лишний кейс в
эталоне, holdout использовался для настройки, порог не зарегистрирован) —
явный ``EvalIntegrityError``/``EvalBlockedError``; молчаливого pass нет.
Настоящие данные S-43a сюда не подставляются: только замороженные артефакты
владельца, когда они появятся.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from django.conf import settings

from institute.domain.eval_metrics import MetricConfigError, validate_metric_specs

EVAL_REF_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{1,127}$')
MANIFEST_SCHEMA = 'mpi.eval_manifest.v1'
THRESHOLDS_SCHEMA = 'mpi.eval_thresholds.v1'
HOLDOUT_SCHEMA = 'mpi.eval_holdout.v1'
REQUIRED_ARTIFACTS = ('cases', 'reference', 'holdout', 'thresholds')


class EvalBlockedError(Exception):
    """Исполнение оценки невозможно (нет eval_ref/каталога/набора)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message

    def __str__(self) -> str:
        return f'{self.code}: {self.message}'


class EvalIntegrityError(Exception):
    """Набор не заморожен/повреждён/нарушены правила анти-тюнинга → invalid."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message

    def __str__(self) -> str:
        return f'{self.code}: {self.message}'


@dataclass(frozen=True)
class FrozenDataset:
    eval_ref: str
    dataset_version: str
    dataset_dir: Path
    manifest: dict
    manifest_sha256: str
    cases_sha256: str
    reference_sha256: str
    holdout_sha256: str
    thresholds_sha256: str
    cases: tuple[dict, ...]
    reference: dict[str, dict]
    holdout_ids: frozenset[str]
    thresholds: dict
    rules: dict = field(default_factory=dict)

    @property
    def holdout_cases(self) -> list[dict]:
        return [case for case in self.cases if case['case_id'] in self.holdout_ids]

    @property
    def metrics(self) -> list[dict]:
        return validate_metric_specs(self.thresholds.get('metrics') or [])


def catalog_root(catalog_dir=None) -> Path | None:
    if catalog_dir is not None:
        return Path(catalog_dir)
    configured = getattr(settings, 'INSTITUTE_EVAL_CATALOG_DIR', '') or ''
    if isinstance(configured, str) and configured.strip():
        return Path(configured.strip())
    return None


def validate_eval_ref(eval_ref) -> str:
    if not isinstance(eval_ref, str) or not eval_ref.strip():
        raise EvalBlockedError('eval_ref_missing', 'eval_ref не задан — оценка запрещена.')
    ref = eval_ref.strip()
    if not EVAL_REF_RE.match(ref):
        raise EvalBlockedError(
            'eval_ref_invalid',
            f'eval_ref {eval_ref!r} не соответствует формату ключа каталога '
            f'[A-Za-z0-9][A-Za-z0-9._-]{{1,127}}.',
        )
    return ref


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_json(path: Path, artifact: str):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError as exc:
        raise EvalIntegrityError(f'{artifact}_missing', f'Артефакт {artifact} отсутствует.') from exc
    except (OSError, ValueError) as exc:
        raise EvalIntegrityError(
            f'{artifact}_invalid', f'Артефакт {artifact} не читается как JSON: {exc}',
        ) from exc


def _read_jsonl(path: Path, artifact: str) -> list[dict]:
    try:
        lines = path.read_text(encoding='utf-8').splitlines()
    except FileNotFoundError as exc:
        raise EvalIntegrityError(f'{artifact}_missing', f'Артефакт {artifact} отсутствует.') from exc
    except OSError as exc:
        raise EvalIntegrityError(f'{artifact}_invalid', f'Артефакт {artifact} не читается: {exc}') from exc
    rows: list[dict] = []
    for lineno, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError as exc:
            raise EvalIntegrityError(
                f'{artifact}_invalid', f'{artifact}:{lineno} — не JSON: {exc}',
            ) from exc
        if not isinstance(row, dict):
            raise EvalIntegrityError(f'{artifact}_invalid', f'{artifact}:{lineno} — не объект.')
        rows.append(row)
    return rows


def _artifact(dataset_dir: Path, manifest: dict, name: str) -> tuple[Path, bytes, str]:
    files = manifest.get('files')
    if not isinstance(files, dict) or not isinstance(files.get(name), dict):
        raise EvalIntegrityError('manifest_invalid', f'Манифест не перечисляет артефакт {name}.')
    entry = files[name]
    rel = entry.get('path')
    expected = entry.get('sha256')
    if not isinstance(rel, str) or not rel or Path(rel).is_absolute() or '..' in Path(rel).parts:
        raise EvalIntegrityError('manifest_invalid', f'Небезопасный путь артефакта {name}.')
    if not isinstance(expected, str) or not re.fullmatch(r'[0-9a-f]{64}', expected):
        raise EvalIntegrityError('manifest_invalid', f'Некорректный SHA-256 артефакта {name}.')
    path = (dataset_dir / rel).resolve()
    try:
        path.relative_to(dataset_dir.resolve())
    except ValueError as exc:
        raise EvalIntegrityError('manifest_invalid', f'Путь артефакта {name} вне набора.') from exc
    try:
        data = path.read_bytes()
    except FileNotFoundError as exc:
        raise EvalIntegrityError(f'{name}_missing', f'Артефакт {name} ({rel}) отсутствует.') from exc
    except OSError as exc:
        raise EvalIntegrityError(f'{name}_invalid', f'Артефакт {name} не читается: {exc}') from exc
    actual = _sha256(data)
    if actual != expected:
        raise EvalIntegrityError(
            'artifact_hash_mismatch',
            f'Подмена/повреждение артефакта {name}: sha256 {actual} != {expected}.',
        )
    return path, data, actual


def _index_unique(rows: list[dict], artifact: str, id_field: str) -> dict[str, dict]:
    indexed: dict[str, dict] = {}
    for row in rows:
        key = row.get(id_field)
        if not isinstance(key, str) or not key.strip():
            raise EvalIntegrityError(f'{artifact}_invalid', f'{artifact}: строка без {id_field}.')
        if key in indexed:
            raise EvalIntegrityError(f'{artifact}_duplicate', f'{artifact}: дубль {id_field}={key!r}.')
        indexed[key] = row
    return indexed


def load_dataset(eval_ref, catalog_dir=None) -> FrozenDataset:
    ref = validate_eval_ref(eval_ref)
    root = catalog_root(catalog_dir)
    if root is None:
        raise EvalBlockedError('catalog_not_configured', 'Каталог eval-наборов не настроен.')
    dataset_dir = root / ref
    manifest_path = dataset_dir / 'manifest.json'
    if not manifest_path.is_file():
        raise EvalBlockedError('dataset_not_found', f'Замороженный набор {ref!r} не найден в каталоге.')
    try:
        manifest_bytes = manifest_path.read_bytes()
        manifest = json.loads(manifest_bytes.decode('utf-8'))
    except (OSError, ValueError) as exc:
        raise EvalIntegrityError('manifest_invalid', f'manifest.json не читается: {exc}') from exc
    if not isinstance(manifest, dict):
        raise EvalIntegrityError('manifest_invalid', 'manifest.json — не объект.')
    if manifest.get('schema') != MANIFEST_SCHEMA:
        raise EvalIntegrityError('manifest_invalid', f'Неизвестная схема манифеста: {manifest.get("schema")!r}.')
    if manifest.get('eval_ref') != ref:
        raise EvalIntegrityError('manifest_eval_ref_mismatch', 'eval_ref манифеста не совпадает с запрошенным.')
    if manifest.get('status') != 'frozen':
        raise EvalIntegrityError('dataset_not_frozen', f'Набор не заморожен (status={manifest.get("status")!r}).')
    dataset_version = manifest.get('dataset_version')
    if not isinstance(dataset_version, str) or not dataset_version.strip():
        raise EvalIntegrityError('manifest_invalid', 'В манифесте не указана версия набора.')
    if not isinstance(manifest.get('frozen_at'), str) or not manifest['frozen_at'].strip():
        raise EvalIntegrityError('manifest_invalid', 'В манифесте не указана дата заморозки.')
    if manifest.get('holdout_used_for_tuning') is not False:
        raise EvalIntegrityError(
            'holdout_used_for_tuning',
            'Манифест не подтверждает, что holdout не использовался для настройки.',
        )
    if manifest.get('evaluation_scope') != 'holdout':
        raise EvalIntegrityError(
            'evaluation_scope_invalid',
            f'Оценка допускается только по holdout; scope={manifest.get("evaluation_scope")!r}.',
        )

    paths: dict[str, Path] = {}
    hashes: dict[str, str] = {}
    for name in REQUIRED_ARTIFACTS:
        path, _data, digest = _artifact(dataset_dir, manifest, name)
        paths[name] = path
        hashes[name] = digest

    cases_rows = _read_jsonl(paths['cases'], 'cases')
    cases_index = _index_unique(cases_rows, 'cases', 'case_id')
    for case in cases_rows:
        if 'inputs' in case and not isinstance(case['inputs'], dict):
            raise EvalIntegrityError('cases_invalid', f'{case["case_id"]}: inputs должен быть объектом.')

    reference_rows = _read_jsonl(paths['reference'], 'reference')
    reference = _index_unique(reference_rows, 'reference', 'case_id')
    case_ids = set(cases_index)
    ref_ids = set(reference)
    if case_ids - ref_ids:
        raise EvalIntegrityError(
            'reference_missing_cases',
            f'В эталоне нет кейсов: {sorted(case_ids - ref_ids)[:10]}.',
        )
    if ref_ids - case_ids:
        raise EvalIntegrityError(
            'reference_extra_cases',
            f'В эталоне лишние кейсы: {sorted(ref_ids - case_ids)[:10]}.',
        )

    holdout_doc = _read_json(paths['holdout'], 'holdout')
    if not isinstance(holdout_doc, dict):
        raise EvalIntegrityError('holdout_invalid', 'holdout_manifest.json — не объект.')
    if holdout_doc.get('schema') != HOLDOUT_SCHEMA:
        raise EvalIntegrityError(
            'holdout_invalid', f'Схема holdout обязательна ({HOLDOUT_SCHEMA}), получено '
                               f'{holdout_doc.get("schema")!r}.'
        )
    if holdout_doc.get('eval_ref') != ref:
        raise EvalIntegrityError('holdout_invalid', 'eval_ref holdout_manifest не совпадает с набором.')
    if holdout_doc.get('used_for_tuning') is not False:
        raise EvalIntegrityError(
            'holdout_used_for_tuning',
            'holdout_manifest не подтверждает used_for_tuning=false — оценка невалидна.',
        )
    raw_ids = holdout_doc.get('case_ids')
    if not isinstance(raw_ids, list) or not raw_ids or not all(isinstance(x, str) for x in raw_ids):
        raise EvalIntegrityError('holdout_invalid', 'holdout.case_ids пуст или некорректен.')
    if len(set(raw_ids)) != len(raw_ids):
        raise EvalIntegrityError('holdout_invalid', 'holdout.case_ids содержит дубли.')
    holdout_ids = frozenset(raw_ids)
    if holdout_ids - case_ids:
        raise EvalIntegrityError(
            'holdout_unknown_cases',
            f'holdout ссылается на неизвестные кейсы: {sorted(holdout_ids - case_ids)[:10]}.',
        )
    for case in cases_rows:
        flagged = case.get('holdout')
        if flagged is not None and bool(flagged) != (case['case_id'] in holdout_ids):
            raise EvalIntegrityError(
                'holdout_flag_mismatch',
                f'{case["case_id"]}: флаг holdout не совпадает с holdout_manifest.',
            )

    thresholds = _read_json(paths['thresholds'], 'thresholds')
    if not isinstance(thresholds, dict):
        raise EvalIntegrityError('thresholds_invalid', 'thresholds.json — не объект.')
    if thresholds.get('schema') != THRESHOLDS_SCHEMA:
        raise EvalIntegrityError(
            'thresholds_invalid', f'Схема thresholds обязательна ({THRESHOLDS_SCHEMA}), получено '
                                  f'{thresholds.get("schema")!r}.'
        )
    if thresholds.get('eval_ref') != ref:
        raise EvalIntegrityError('thresholds_invalid', 'eval_ref конфигурации порогов не совпадает с набором.')
    if thresholds.get('status') != 'registered':
        raise EvalIntegrityError(
            'thresholds_not_registered',
            f'Пороги не в статусе registered (status={thresholds.get("status")!r}).',
        )
    if not isinstance(thresholds.get('registered_at'), str) or not thresholds['registered_at'].strip():
        raise EvalIntegrityError('thresholds_not_registered', 'Пороги не предрегистрированы (нет registered_at).')
    if 'metrics' not in thresholds and isinstance(thresholds.get('hypotheses'), list):
        raise EvalIntegrityError(
            'thresholds_format_unsupported',
            'Формат hypotheses S-43a требует адаптера metric_id/params; используйте metrics.',
        )
    try:
        validate_metric_specs(thresholds.get('metrics') or [])
    except MetricConfigError as exc:
        raise EvalIntegrityError('metric_config_invalid', str(exc)) from exc

    return FrozenDataset(
        eval_ref=ref,
        dataset_version=dataset_version.strip(),
        dataset_dir=dataset_dir,
        manifest=manifest,
        manifest_sha256=_sha256(manifest_bytes),
        cases_sha256=hashes['cases'],
        reference_sha256=hashes['reference'],
        holdout_sha256=hashes['holdout'],
        thresholds_sha256=hashes['thresholds'],
        cases=tuple(sorted(cases_rows, key=lambda row: row['case_id'])),
        reference=reference,
        holdout_ids=holdout_ids,
        thresholds=thresholds,
        rules=dict(thresholds.get('rules') or {}),
    )
