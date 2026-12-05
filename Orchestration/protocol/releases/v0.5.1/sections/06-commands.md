# 06. Семантические операции

## Смысл команд

R-CMD-001. Команда — намерение пользователя, выраженное обычным языком в ChatGPT. Выполнять его через доступные Maestro и native Library операции. Наличие описания операции не доказывает доступность инструмента в текущем чате.

R-CMD-002. Поддерживаются 14 намерений: PROJECT_BOOTSTRAP, BRANCH_LIST, BRANCH_CREATE, BRANCH_RESUME, BRANCH_CLOSURE_CRITERIA, BRANCH_ARCHIVE, BRANCH_RESTORE, SELF_ARCHIVE_PREPARE, PROJECT_UPGRADE, VERSION_CHECK, INDEPENDENT_AUDIT, HANDOFF, STATUS_READ, HELP.

R-CMD-003. BRANCH_COMPLETE не вводится: «закрой ветку» относится к BRANCH_ARCHIVE. «Архивируй себя» относится к текущему чату и только к подготовке handoff.

R-CMD-004. Для каждого намерения определить точный project_name, подтверждённый Library root, локальный pin, объект, штатную операцию, побочные эффекты, разрешение, ожидаемый результат и способ проверки.

R-CMD-005. Однозначная явная просьба об архивировании конкретной ветки уже разрешает move этой ветки; не требовать повторного формального согласования. Неоднозначный ID требует уточнения.

R-CMD-006. BRANCH_CLOSURE_CRITERIA, BRANCH_LIST, STATUS_READ, VERSION_CHECK и HELP по умолчанию read-only. VERSION_CHECK не запускает повторяющийся мониторинг без отдельного opt-in.

R-CMD-007. Указывать проверенный уровень: DOCUMENTED, PLUGIN_INSTALLED, TOOL_AVAILABLE, EXECUTED, READBACK_CONFIRMED. Один уровень не доказывает следующий.

R-CMD-008. Публикация исходников Skill не доказывает его установку в аккаунте. Публикация STABLE не обновляет local pins автоматически. Не заявлять установку без подтверждённого Plugin Manager readback.

R-CMD-009. Неуспех и неопределённый исход опасного действия сохранять с точным ID и причиной; не делать второй send, archive или delete для «проверки» без сверки первого.

R-CMD-010. Chat lifecycle отделён от branch lifecycle. voice_create, voice_rename и voice_archive работают с точными ChatGPT chat IDs; BRANCH_ARCHIVE перемещает только Library branch. Архивировать migration chat можно после принятого handoff и подтверждённой остановки прежнего writer; использовать exact chat ID, voice_archive и последующий readback.

R-CMD-011. Для зарегистрированного проекта предпочитать project_name; Maestro обязан разрешить и проверить точный Project ID внутри tenant. Не подменять его похожим именем или ID из другого tenant.

## Границы интерфейса

Семантические команды работают через обычный чат и доступные инструменты ChatGPT/Maestro. Не создавать отдельный проектный сервер, CLI, универсальную очередь или технический контроллер, если это не требуется отдельным разрешённым engineering-проектом.
