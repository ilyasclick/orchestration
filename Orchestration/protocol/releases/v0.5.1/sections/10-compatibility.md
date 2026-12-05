# 10. Совместимость и отказоустойчивость

## Исторические проекты

R-COMP-001. Версия 0.3.0 использует собственный реестр веток, root STATUS/INDEX и serial; новые правила не применяются к ней автоматически.

R-COMP-002. Версии 0.4.0–0.4.3 используют свои исторические правила marker, branches и Library. Применять exact контракт принятой версии до явной миграции.

R-COMP-003. 0.4.3 исторически требует универсальную UI Project instruction при согласованном PROJECT_UPGRADE. Для перехода на 0.5.1 это единственное требование явно superseded правилами R-ENTRY-005/R-UP-008: не читать, не создавать, не требовать, не копировать и не изменять Project instructions. Остальные применимые правила 0.4.3, включая сохранение локальных ограничений и предметных данных, остаются в силе.

R-COMP-004. 0.5.0 — immutable historical self-contained STABLE. Его PROJECT_INSTRUCTIONS_TEMPLATE.md остаётся историческим файлом, но не используется при bootstrap или upgrade. Его manifest AUDIT_FAIL и owner waiver — исторические факты, не независимый PASS. Если проект уже принял 0.5.0, переход на 0.5.1 начинается с 0.5.0; не повторять миграцию 0.5.0.

R-COMP-005. 0.5.1 — самостоятельный self-contained корпус с пустым inheritance и без PROJECT_INSTRUCTIONS_TEMPLATE.md. Ни старый Skill bundle, ни шаблон 0.4.3/0.5.0 не наследуются.

## Источник версии и legacy readers

R-COMP-006. Для существующего проекта local adopted pin в native Library остаётся авторитетным до отдельного PROJECT_UPGRADE. Глобальный CURRENT.md — только production pointer для новых проектов и не переключает существующие проекты.

R-COMP-007. orchestration://protocol/current и section-only orchestration_protocol_section возвращают latest опубликованный STABLE из Maestro registry. Исторический release читается только по exact version. Hardcoded 0.4.3/0.5.0, stale bundle и silent fallback запрещены.

R-COMP-008. GitHub main/CURRENT.md, Library /Orchestration/protocol/CURRENT.md и Maestro registry должны указывать одну версию, source ref/commit и manifest digest. До полного совпадения новые bootstrap/upgrade блокируются; existing local pins не меняются.

R-COMP-009. Case-only пути (Status/status, Protocol/protocol) считать одним объектом только после подтверждения физического ID. Не объединять и не переименовывать их по строковому сходству.

R-COMP-010. Library instructions/core, local roles и safety — проектные документы и gates. Они не являются UI Project instructions; сохранять их и применять по scope. Отсутствие необязательной Library темы не требует копирования universal template.

R-COMP-011. Domain/legal/privacy/safety HOLD, NDA, owner approval, access restrictions и внешние обязательные разрешения не снимаются переходом на 0.5.1. Если их перенос или совместимость не подтверждены, миграция блокируется.

## Штатные возможности и доказательства

R-COMP-012. Доступность функции в интерфейсе не означает, что агенту предоставлен инструмент. При отсутствии штатной операции назвать конкретный блокер и не подменять её локальным файлом или текстом ответа.

R-COMP-013. Текст ответа, локальный файл, опубликованный исходник, квитанция отправки и повторное чтение Library — разные доказательства. Не выдавать одно за другое.

R-COMP-014. Публикация Skill source не доказывает установку Skill. Отдельная установка подтверждается только через доступный Plugin Manager readback.

R-COMP-015. При частичном сбое сохранять точный ID, фактическое состояние и следующий шаг; не запускать бесконечные ретраи и не создавать дубли.
