# Orchestration — модульный протокол 0.5.1

Статус: STABLE 0.5.1. Дата выпуска: 2026-12-05. Публикация не означает автоматического принятия версии отдельным проектом.
База изменений: 0.5.0 STABLE. Релиз 0.5.1 является самостоятельным полным корпусом: inheritance пустой. Исторические STABLE остаются неизменными и применяются только к проектам, которые их приняли.

## Источник истины и идентификация проекта

Для существующего проекта обязательна последовательность: точный project_name в tenant registry Maestro → проверенный Library root → фактический локальный pin в Library → точный опубликованный STABLE из Maestro protocol registry. ChatGPT Project instructions не являются источником идентичности, полномочий, версии или управляющего контекста.

Maestro protocol registry — runtime-источник точного опубликованного содержимого и latest STABLE. GitHub source ref/commit и Library release folder — проверяемые неизменяемые копии. Library CURRENT.md и GitHub main/CURRENT.md — глобальные указатели для новых проектов; они должны совпадать с Maestro latest, но никогда не заменяют локальный pin существующего проекта. Любое расхождение блокирует новый bootstrap и release-based upgrade; fallback запрещён.

## Состав и порядок применения

| Раздел | Файл | Назначение |
|---|---|---|
| 01 | sections/01-foundation.md | Полномочия, роли, изоляция |
| 02 | sections/02-version-resolver.md | Tenant binding, local pin, точный release |
| 03 | sections/03-storage.md | Library, локальные документы и переходы |
| 04 | sections/04-branches-handoff.md | Ветки, архив и передача |
| 05 | sections/05-incidents-evidence.md | Инциденты, выполнение и доставка |
| 06 | sections/06-commands.md | Семантика операций и границы chat lifecycle |
| 07 | sections/07-monitoring.md | Явное разрешение мониторинга |
| 08 | sections/08-project-upgrade.md | Изолированное обновление проекта |
| 09 | sections/09-release-audit.md | Независимый аудит релиза и правила миграционного аудита |
| 10 | sections/10-compatibility.md | Историческая совместимость и отказоустойчивость |

## Правила входа

R-ENTRY-001. Сначала установить точный проект через зарегистрированный project_name Maestro. Проверить его binding, Library root и Project ID. Не выводить корень из имени чата, UI-названия, памяти или похожего каталога.

R-ENTRY-002. Для существующего проекта определить локальный pin по native Library marker и применимому legacy-контракту. Только после этого читать точную версию протокола из Maestro registry. Глобальный CURRENT не является локальным pin.

R-ENTRY-003. Обязательный маршрут: этот вход, 01, 02, 03, 10 и все применимые локальные документы. Для PROJECT_UPGRADE дополнительно 04, 05, 06, 08; для выпуска — 09 и все затронутые разделы. Не читать всю Library рекурсивно без предметной необходимости.

R-ENTRY-004. Прямое решение владельца имеет приоритет над планом агента в пределах допустимых прав. Реальные domain, legal, privacy и safety gates сохраняются. Отсутствие локального документа или пустой каталог не создаёт разрешение.

R-ENTRY-005. При bootstrap и PROJECT_UPGRADE запрещено читать, создавать, требовать, копировать или изменять ChatGPT Project instructions. Не формировать и не сохранять универсальный UI-инструкционный шаблон. Не требовать ручного изменения настроек проекта. Это правило относится к UI Project instructions и не отменяет локальные Library-документы.

R-ENTRY-006. instructions/core/, instructions/local/roles/ и instructions/local/safety/, если они уже существуют в Library проекта, — обычные локальные документы управления и ограничения. Они не являются ChatGPT Project instructions. Сохранять их смысл и применять локальные gates; не копировать их из универсального шаблона и не создавать пустые разделы ради формы.

R-ENTRY-007. Использовать только точный опубликованный STABLE. Draft, stale Skill bundle, GitHub main без сверки, локальный snapshot и старый bundled resource не являются fallback. При несовпадении версии, source commit или digest опасные записи блокируются.

## Карта дополнительных обязательных разделов

| Сценарий | Дополнительные разделы |
|---|---|
| PROJECT_BOOTSTRAP / BRANCH_LIST / STATUS_READ / HELP | 06; 04 при работе с ветками; 05 при фиксации результата |
| BRANCH_CREATE / RESUME / CLOSURE_CRITERIA / ARCHIVE / RESTORE / HANDOFF | 04, 05, 06 |
| Существенное действие, внешний контакт, доставка, результат, инцидент | 05; 06 при смысловой операции |
| VERSION_CHECK, повторная проверка или мониторинг | 07, 05, 06 |
| PROJECT_UPGRADE, нормализация, изменение local pin | 02, 03, 04, 05, 06, 08, 10 |
| INDEPENDENT_AUDIT / выпуск | 09, 05, 06 и все затронутые разделы; для полного аудита релиза все 10 |

## Статус и историческая совместимость

0.5.0 остаётся immutable historical STABLE. Его release manifest содержит AUDIT_FAIL и owner waiver; waiver не является AUDIT_PASS. Его PROJECT_INSTRUCTIONS_TEMPLATE.md — только исторический файл 0.5.0 и не применяется к новым bootstrap/upgrade.

0.5.1 — самостоятельный корпус без PROJECT_INSTRUCTIONS_TEMPLATE.md и без наследования UI-инструкционного требования 0.4.3/0.5.0. Существующие проекты остаются на собственном local pin до отдельного PROJECT_UPGRADE. Публикация не меняет Project settings, Library pins или состояние установки Skill.

Skill — интерфейс распространения и навигации, а не runtime-источник версии. Публикация исходников не доказывает установку Skill в аккаунте. Если Maestro registry недоступен или unhealthy, bootstrap и PROJECT_UPGRADE блокируются. GitHub, Library release folder и bundled Skill служат для сверки и аудита, но не являются fallback runtime-источником.
