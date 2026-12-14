"""Generate the candidate audit from the immutable 2.2.2-TECH sources."""
import argparse
import csv
import io
import json
import re
from collections import Counter
from graphlib import TopologicalSorter
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[2]
SPEC = ROOT / 'docs/spec/2.2.2-tech'
DEST = ROOT / 'docs/spec'
FR = re.compile(r'FR-\d{2}-\d{2}')
# Repository search entry points. Module-level pointers do not establish FR coverage.
INVENTORY = {
    '01': 'api:health,db,main; tools:build_gate.py',
    '02': 'web:ui.tsx,layout.tsx,vendor/tailadmin',
    '03': 'api:auth,bootstrap',
    '04': 'api:auth; schema:User',
    '05': 'api:dashboard',
    '06': 'api:main,client-profile; schema:Client',
    '07': 'api:sales',
    '08': 'api:main; schema:Task',
    '09': 'api:main; schema:Product',
    '10': 'api:main,sales,unf',
    '11': 'api:sales; schema:Quote',
    '12': 'api:partner,client-profile',
    '13': 'schema:LocalProject; migration:export_demo.py',
    '14': 'api:communication,mail-controller,messenger-controller',
    '15': 'api:automation,internal-actions',
    '16': '',
    '17': 'migration:export_demo.py',
    '18': '',
    '19': 'api:analytics,dashboard',
    '20': 'api:service',
    '21': 'api:partner; schema:PartnerPhoto',
    '22': 'api:service,cloud',
    '23': 'api:service; schema:ServiceRma',
    '24': 'api:logistics-controller,cdek',
    '25': 'schema:LocalTrainingEvent; migration:export_demo.py',
    '26': 'api:service; schema:ServiceKnowledge',
    '27': 'api:ai-controller; core:ollama.ts',
    '28': 'api:integration,unf,bitrix,cloud,telephony,mail,messenger,cdek',
    '29': 'api:partner',
    '30': 'api:customer',
    '31': 'api:auth,integration',
    '32': 'api:auth,client-profile,sales,main; core:runtime-policy.ts',
    '33': 'tools:pilot_backup.py; workflow:pilot-backup-restore.yml',
    '34': 'api:health; tools:build_gate.py',
    '35': 'migration:export_demo.py,plan_import.py,integrity.py,migration_coverage.py',
}
REVIEWED = {
    'FR-01-01': ('PARTIAL', 'next/tools/build_gate.py', 'Синтетический запуск существует. Серверный релиз и повторный staging deploy требуют проверки.'),
    'FR-01-02': ('PARTIAL', 'next/apps/api/src/db.ts', 'Проверяются адрес и marker демо-БД, запрещённая AI-конфигурация. Полная схема окружений отсутствует.'),
    'FR-01-03': ('PARTIAL', 'next/apps/api/src/db.ts', 'Реальная локальная PostgreSQL через Prisma. Отдельные роли и TLS staging требуют проверки.'),
    'FR-01-04': ('PARTIAL', 'next/migration/initialize_guard.sql; next/tools/build_gate.py; next/tests/concurrent_demo_import.py', 'Синтетический первичный импорт сериализован. Журнал и безопасная серия обновлений остаются в работе.'),
    'FR-01-07': ('PARTIAL', 'next/apps/api/src/openapi.ts; next/tests/smoke.mjs', 'OpenAPI и Swagger для маршрутов состояния. Единый формат и остальные REST-контракты в работе.'),
    'FR-01-10': ('PARTIAL', 'next/apps/api/src/health.ts; next/tests/smoke.mjs', 'Добавлены live и ready. Проверка реального отказа и восстановления БД остаётся отдельным AT.'),
    'FR-01-11': ('PARTIAL', 'next/apps/api/src/db.ts; next/apps/api/src/main.ts', 'Есть shutdown hooks и отключение пула. Дренирование фоновых событий требует реализации.'),
    'FR-34-01': ('PARTIAL', 'next/apps/api/src/health.ts; next/tests/smoke.mjs', 'Проверяются процесс и marker PostgreSQL. Build info, обязательные зависимости и полный AT в работе.'),
}


# Design-time prerequisites for independently testable W1 contracts. Paired
# interfaces (Auth/Security and Core/observability) are delivered within W1.
W1_CONTRACT_PREREQUISITES = {
    'FR-01-01': ('FR-01-02', 'FR-01-03'),
    'FR-01-02': (),
    'FR-01-03': ('FR-01-02',),
    'FR-01-04': ('FR-01-03',),
    'FR-01-05': ('FR-01-02',),
    'FR-01-06': ('FR-01-05', 'FR-32-04'),
    'FR-01-07': ('FR-01-02',),
    'FR-01-08': ('FR-01-04',),
    'FR-01-09': ('FR-01-08', 'FR-01-10', 'FR-01-11'),
    'FR-01-10': ('FR-01-03',),
    'FR-01-11': ('FR-01-02',),
    'FR-01-12': ('FR-01-04', 'FR-01-10', 'FR-01-11', 'FR-33-08'),
    'FR-02-01': ('FR-03-04', 'FR-32-01'),
    'FR-02-03': ('FR-02-01',),
    'FR-02-04': ('FR-02-01', 'FR-01-07', 'FR-32-03'),
    'FR-02-06': ('FR-02-01', 'FR-01-07', 'FR-32-03'),
    'FR-02-10': ('FR-02-01', 'FR-01-07'),
    'FR-02-11': ('FR-02-01',),
    'FR-03-01': ('FR-01-04', 'FR-32-01', 'FR-32-04'),
    'FR-03-02': ('FR-03-01', 'FR-32-01'),
    'FR-03-03': ('FR-03-02',),
    'FR-03-04': ('FR-03-01', 'FR-32-08'),
    'FR-03-05': ('FR-03-04', 'FR-32-06'),
    'FR-03-06': ('FR-03-05',),
    'FR-03-07': ('FR-03-04',),
    'FR-03-08': ('FR-03-04',),
    'FR-03-09': ('FR-03-04', 'FR-32-04'),
    'FR-03-10': ('FR-03-04', 'FR-32-04'),
    'FR-03-11': ('FR-03-07', 'FR-03-08'),
    'FR-03-12': ('FR-03-11', 'FR-32-04'),
    'FR-04-01': ('FR-01-04', 'FR-32-01'),
    'FR-04-03': ('FR-04-01',),
    'FR-04-04': ('FR-04-03', 'FR-03-02'),
    'FR-04-05': ('FR-04-04', 'FR-32-02'),
    'FR-04-06': ('FR-04-04', 'FR-32-01', 'FR-32-04'),
    'FR-04-07': ('FR-04-04', 'FR-32-03'),
    'FR-04-09': ('FR-04-04', 'FR-32-02', 'FR-32-04'),
    'FR-04-10': ('FR-04-09', 'FR-03-12'),
    'FR-28-01': ('FR-01-05', 'FR-32-05'),
    'FR-28-02': ('FR-28-01', 'FR-32-06'),
    'FR-28-03': ('FR-28-02', 'FR-32-07'),
    'FR-28-04': ('FR-28-01',),
    'FR-28-12': ('FR-28-02', 'FR-01-09'),
    'FR-28-13': ('FR-28-12', 'FR-32-04'),
    'FR-28-14': ('FR-28-02', 'FR-01-09', 'FR-32-04'),
    'FR-31-01': ('FR-03-01', 'FR-01-02'),
    'FR-31-02': ('FR-03-02', 'FR-03-12', 'FR-04-06'),
    'FR-31-03': ('FR-32-01', 'FR-32-04'),
    'FR-31-04': ('FR-01-06', 'FR-31-09'),
    'FR-31-05': ('FR-31-01', 'FR-32-04'),
    'FR-31-06': ('FR-31-05', 'FR-32-03'),
    'FR-31-07': ('FR-31-05',),
    'FR-31-09': ('FR-32-04',),
    'FR-31-10': ('FR-01-11', 'FR-31-09'),
    'FR-31-11': ('FR-31-10', 'FR-01-12', 'FR-34-01'),
    'FR-32-01': ('FR-01-04',),
    'FR-32-02': ('FR-32-01',),
    'FR-32-03': ('FR-32-02',),
    'FR-32-04': ('FR-01-04',),
    'FR-32-05': ('FR-32-01', 'FR-32-04', 'FR-32-06'),
    'FR-32-06': ('FR-01-02',),
    'FR-32-07': ('FR-01-02',),
    'FR-32-08': ('FR-01-07',),
    'FR-32-09': ('FR-32-02', 'FR-32-04', 'FR-32-08'),
    'FR-32-10': ('FR-32-02', 'FR-32-04'),
    'FR-32-11': (),
    'FR-32-12': ('FR-32-04', 'FR-34-10'),
    'FR-33-01': ('FR-32-06', 'FR-32-10'),
    'FR-33-02': ('FR-33-01', 'FR-01-03'),
    'FR-33-03': ('FR-33-02',),
    'FR-33-04': ('FR-33-01', 'FR-32-09'),
    'FR-33-06': ('FR-33-01', 'FR-32-07'),
    'FR-33-07': ('FR-33-02', 'FR-33-04', 'FR-33-06'),
    'FR-33-08': ('FR-33-03', 'FR-33-07'),
    'FR-33-09': ('FR-33-08',),
    'FR-33-10': ('FR-33-02', 'FR-34-08'),
    'FR-34-01': ('FR-01-10',),
    'FR-34-02': ('FR-01-07',),
    'FR-34-03': ('FR-01-03',),
    'FR-34-04': ('FR-01-01',),
    'FR-34-05': ('FR-01-09', 'FR-32-02'),
    'FR-34-07': ('FR-32-07', 'FR-33-07'),
    'FR-34-08': ('FR-01-07',),
    'FR-34-09': ('FR-01-08', 'FR-34-08'),
    'FR-34-10': ('FR-34-01', 'FR-34-02', 'FR-34-05', 'FR-34-07'),
}

EARLY_CAPABILITIES = {
    'FR-22-04': {
        'stage': 'E2', 'fullStage': 'E4', 'owner': 'Equipment',
        'scope': 'Базовая команда Site без телеметрии',
        'consumerIds': ['FR-07-03'],
        'earlyTests': ['DD-11', 'DD-12', 'DD-29'],
        'contract': '../integration-contracts.md#ранние-внутренние-контракты',
        'prerequisites': ['FR-32-02'],
    },
    'FR-11-10': {
        'stage': 'E1', 'fullStage': 'E3', 'owner': 'Documents',
        'scope': 'Начальный контракт защищённой файловой загрузки',
        'consumerIds': ['FR-33-04', 'SUP-03'],
        'contract': '../integration-contracts.md#ранние-внутренние-контракты',
        'prerequisites': ['FR-32-09'],
    },
}


def registry(sheet):
    rows = iter(sheet.values)
    headers = next(rows)
    return [dict(zip(headers, row)) for row in rows if row[0]]


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def declared_requirements(sources):
    """Represent workbook declarations without promoting them to hard edges."""
    module_profiles = {}
    individual = {}
    sup_pattern = re.compile(r'(\d{2})-(\d{2}(?:/\d{2})*)')

    for key, row in sources.items():
        declaration = row['Зависимости']
        individual[key] = {
            'scenario': row['Бизнес-сценарий'],
            'fullStage': row['Этап'],
            'acceptanceTest': row['AT'],
        }
        if row['Тип'] == 'FR':
            module_id = key.split('-')[1]
            clauses = declaration.split(', ') if module_id == '01' else declaration.split('; ')
            capabilities = [clause for clause in clauses if 'не зависят' not in clause and clause not in sources]
            supplements = [clause for clause in clauses if clause in sources]
            profile = {
                'module': row['Модуль'],
                'sourceText': declaration,
                'capabilities': capabilities,
                'associatedSupplementIds': supplements,
                'constraints': [clause for clause in clauses if 'не зависят' in clause],
            }
            existing = module_profiles.setdefault(module_id, profile)
            require(existing == profile, f'Workbook declarations diverge within module {module_id}')
            individual[key]['capabilityProfile'] = module_id
            continue

        references, timing = declaration.removeprefix('FR-').split('; ', 1)
        covers = []
        for reference in references.split(','):
            parsed = sup_pattern.fullmatch(reference)
            require(parsed is not None, f'Invalid supplemental trace for {key}: {reference}')
            module_id, parts = parsed.groups()
            covers.extend(f'FR-{module_id}-{part}' for part in parts.split('/'))
        require(len(set(covers)) == len(covers) and all(target in sources for target in covers),
                f'Duplicate or unknown target in supplemental trace for {key}')
        individual[key].update({'sourceText': declaration, 'linkedFrIds': covers, 'timing': timing})

    require(len(module_profiles) == 35, 'Source module coverage differs')
    require({item['scenario'] for item in individual.values()} == {f'B{i:02}' for i in range(1, 9)},
            'Source business-scenario coverage differs')
    return module_profiles, individual


def declared_tests(tests, sources):
    links = {}
    for test in tests:
        key = test['Тест']
        references = test['Основные FR (проектная трассировка)'].split(', ')
        require(len(set(references)) == len(references) and
                all(FR.fullmatch(target) and target in sources for target in references),
                f'Duplicate or unknown requirement in transversal test {key}')
        links[key] = {
            'fullStage': test['Этап полной приёмки'],
            'linkedFrIds': references,
            'earlyAndRegression': test['Ранний контракт / регрессия'],
        }
    return links


def generate():
    workbook = load_workbook(next(SPEC.glob('*.xlsx')), read_only=True, data_only=True)
    try:
        requirements = registry(workbook['FR_SUP'])
        tests = registry(workbook['DD_OWN'])
        individual = registry(workbook['FR'])
    finally:
        workbook.close()
    sources = {r['ID']: r for r in requirements}
    require(len(sources) == len(requirements), 'Duplicate requirements')
    require(Counter(r['Тип'] for r in requirements) == {'FR': 398, 'SUP': 12}, 'FR/SUP totals differ')
    require(Counter(r['Тест'].split('-')[0] for r in tests) == {'DD': 53, 'OWN': 20}
            and len({r['Тест'] for r in tests}) == 73, 'DD/OWN totals differ')
    catalog = next(SPEC.glob('02_*')).read_text(encoding='utf-8')
    headings = re.findall(r'^### (FR-\d{2}-\d{2})\s', catalog, re.M)
    fr_ids = {k for k in sources if FR.fullmatch(k)}
    require(len(headings) == len(fr_ids) and set(headings) == fr_ids == {r['FR ID'] for r in individual},
            'FR identifiers differ between catalog and registries')

    architecture = next(SPEC.glob('01_*')).read_text(encoding='utf-8')
    packages = {key: FR.findall(line) for key, line in re.findall(r'^\*\*(W[123]\.\d) (.+)$', architecture, re.M)}
    owners = {item: key for key, items in packages.items() for item in items}
    mvp = {r['ID'] for r in requirements if r['MVP'] == 'Да' and r['Тип'] == 'FR'}
    require(len(packages) == 14 and len(owners) == 215 and len(owners) == sum(map(len, packages.values()))
            and set(owners) == mvp, 'Work packages do not match option A')
    require(Counter(sources[key]['Этап'] for key in mvp) == {'E1': 85, 'E2': 57, 'E3': 73}, 'MVP stage totals differ')
    require(sum(r['MVP'] == 'Да' and r['Тип'] == 'SUP' for r in requirements) == 7, 'MVP SUP total differs')
    require(set(W1_CONTRACT_PREREQUISITES) == {key for key in mvp if sources[key]['Этап'] == 'E1'},
            'The individual W1 graph must cover every E1 requirement')
    require(all(target in W1_CONTRACT_PREREQUISITES for deps in W1_CONTRACT_PREREQUISITES.values()
                for target in deps), 'W1 graph has an unavailable prerequisite')
    tuple(TopologicalSorter(W1_CONTRACT_PREREQUISITES).static_order())
    for key, capability in EARLY_CAPABILITIES.items():
        require(sources[key]['Этап'] == capability['fullStage'] and
                capability['stage'] < capability['fullStage'], f'Incorrect early capability stage: {key}')


    prerequisites = {'G-E0-FOUNDATION': []}
    previous = 'G-E0-FOUNDATION'
    for stage in range(1, 4):
        current = [key for key in packages if key.startswith(f'W{stage}.')]
        prerequisites.update({key: [previous] for key in current})
        previous = f'G-E{stage}'
        prerequisites[previous] = current
    prerequisites['G-MVP-ACCEPT'] = ['G-E3']
    for stage, gate in [(4, 'G-MVP-ACCEPT'), (5, 'G-E4'), (6, 'G-E5')]:
        prerequisites[f'G-E{stage}'] = [gate]
    tuple(TopologicalSorter(prerequisites).static_order())

    reviewed = dict(REVIEWED)
    with (DEST / 'review-e1.tsv').open(encoding='utf-8', newline='') as source:
        for row in csv.DictReader(source, delimiter='\t'):
            key = row['ID']
            require(key not in reviewed, f'Duplicate audit record: {key}')
            reviewed[key] = (row['Статус аудита'], row['Проверенный путь'], row['Обоснование'])
            for path in row['Проверенный путь'].split('; '):
                require((ROOT / path).exists(), f'Invalid audit source for {key}: {path}')
    require(set(reviewed) == {key for key in mvp if sources[key]['Этап'] == 'E1'},
            'Individual review must cover all 85 E1 FR for option A')

    reviewed.update({
        'FR-01-01': ('PARTIAL', 'deploy/staging/compose.yaml; deploy/staging/check-stage.sh',
                     'Закрытый Docker staging прошёл в CI 48954024845. Целевой запуск и B01 открыты.'),
        'FR-01-03': ('PARTIAL', 'deploy/staging/init-db.sh; next/tests/core_role_upgrade_pg.py',
                     'Проверены раздельные роли PostgreSQL синтетического staging и Core. Целевая квалификация открыта.'),
        'FR-33-03': ('PARTIAL', 'next/tests/core_pitr_pg.py; docs/restore-runbook.md',
                     'Физическое PITR и измерения RTO/RPO подтверждены в CI 48954024845 для синтетического сценария. Полный NFR-07 открыт.'),
        'FR-01-04': ('PARTIAL', 'next/tools/core_migrate.py; next/tests/core_dev_pg.py',
                     'Журнал и общий fence импорта и worker проверяются в изолированной схеме. Целевой staging и upgrade открыты.'),
        'FR-01-07': ('PARTIAL', 'next/apps/api/src/openapi.ts; next/tests/smoke.mjs',
                     'OpenAPI для health/readiness и синтетической admin-диагностики. Единый формат ошибок и остальные REST-контракты открыты.'),
        'FR-01-10': ('PARTIAL', 'next/apps/api/src/health.ts; next/tests/core_lifecycle_pg.py',
                     'Процессные тесты различают liveness и readiness во время drain; матрица обязательных зависимостей и staging AT открыты.'),
        'FR-01-11': ('PARTIAL', 'next/apps/api/src/shutdown.ts; next/tests/core_lifecycle_pg.py',
                     'Проверен ограниченный drain синтетического worker перед отключением Prisma. Остальные фоновые задачи и staging AT открыты.'),
        'FR-01-05': ('PARTIAL', 'next/packages/core/module-manifest.ts; next/apps/api/src/core-diagnostics.ts; next/apps/api/src/openapi.ts; next/tests/module-manifest.test.cjs; next/tests/smoke.mjs',
                     'Единый Core manifest задаёт версии, обязательность и изменяемость пяти компонентов; необязательные компоненты становятся unavailable при недостающей обязательной зависимости/цикле, обязательные зависимости и циклы блокируют запуск. Read-only диагностика публикует availability. Полный каталог, меню/permissions и сохранение состояния в API открыты.'),
        'FR-01-06': ('PARTIAL', 'next/packages/core/module-manifest.ts; next/tests/module-manifest.test.cjs; next/apps/api/src/core-diagnostics.ts',
                     'Проверен чистый план флага: версия, причина, обязательные зависимости, активные потребители, возможность выключить устаревший unavailable-флаг и защита Auth. PATCH API, атомарное хранение, аудит и обновление permission cache открыты.'),
        'FR-01-08': ('PARTIAL', 'next/migration/core-dev/001_outbox.sql; next/tests/core_dev_pg.py',
                     'Атомарность на синтетической операции и неизменяемость envelope проверены. Доменные интеграции открыты.'),
        'FR-01-09': ('PARTIAL', 'next/apps/api/src/outbox-lifecycle.ts; next/tests/core_lifecycle_pg.py',
                     'Проверяются lifecycle, lease, replay, DLQ, UNKNOWN. Утверждённый deployment и сверка провайдеров открыты.'),
        'FR-34-05': ('PARTIAL', 'next/migration/core-dev/003_queue_metrics.sql; next/tests/core_dev_pg.py',
                     'Счётчики и возраст очереди доступны в прототипе. Сбор, пороги и алармы остаются открыты.'),
        'FR-34-08': ('PARTIAL', 'next/apps/api/src/request-evidence.ts',
                     'HTTP requestId и JSON-лог статуса без содержимого запроса. Сквозная трассировка и хранилище логов открыты.'),
    })

    stream = io.StringIO(newline='')
    writer = csv.writer(stream, delimiter='\t', lineterminator='\n')
    writer.writerow(['ID', 'Функция', 'Этап', 'MVP A', 'Пакет', 'AT', 'Статус аудита',
                     'Проверенный путь', 'Обоснование', 'Кандидаты к ревью по модулю', 'DD', 'OWN'])
    for item in requirements:
        key = item['ID']
        module = key.split('-')[1] if key in fr_ids else ''
        inventory = INVENTORY.get(module, '')
        status, code, note = reviewed.get(key, (
            'REVIEW_REQUIRED' if inventory or not module else 'NO_TARGET_IMPLEMENTATION_IDENTIFIED',
            '', 'Индивидуальные доказательства FR/AT ещё не сопоставлены с исходным контрактом.'))
        writer.writerow([key, item['Название'], item['Этап'], item['MVP'], owners.get(key, ''), item['AT'],
                         status, code, note, inventory, item['DD (группа)'], item['OWN (группа)']])

    module_profiles, individual_declarations = declared_requirements(sources)
    graph = {
        'verified_baseline': 'f80146e41366c410ffcc35575c2b7b260f91e3d4',
        'hard_prerequisites': prerequisites,
        'package_membership': packages,
        'early_capabilities': EARLY_CAPABILITIES,
        'optional_only_under_owner_cr_for_option_b': {
            'n8n': [f'FR-16-{i:02}' for i in (1, 2, 3, 5, 6, 7, 8, 9)],
            'administration': ['FR-31-04', 'FR-31-08', 'FR-31-11'],
            'analytics': ['FR-05-10', 'FR-19-03', 'FR-19-05', 'FR-19-11'],
        },
        'individual_w1_contract_edges': W1_CONTRACT_PREREQUISITES,
        'workbook_module_capability_profiles': module_profiles,
        'workbook_individual_declarations': individual_declarations,
        'workbook_transversal_test_declarations': declared_tests(tests, sources),
        'workbook_review_status': 'DRAFT_E0',
    }
    return {
        DEST / 'trace-222.tsv': stream.getvalue(),
        DEST / 'dependency-222.json': json.dumps(graph, ensure_ascii=False, indent=2) + '\n',
    }


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    for path, content in generate().items():
        if args.check:
            require(path.read_text(encoding='utf-8') == content, f'Stale generated file: {path.name}')
        else:
            path.write_text(content, encoding='utf-8')
