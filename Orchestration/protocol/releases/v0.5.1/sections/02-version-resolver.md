# 02. Tenant binding, local pin и источник версии

## Иерархия авторитетных источников

R-VER-001. Идентичность проекта определяется точной записью tenant registry Maestro: project_name → проверенный Library root + точный Project ID. Использовать project_name для всех операций Maestro с зарегистрированным проектом. Не угадывать регистр, пробелы, алиасы или Project ID.

R-VER-002. Для существующего проекта native Library root из registry — адрес состояния. Перед действием проверить доступность корня и корневые управляющие документы. Если binding отсутствует, противоречив или указывает на другой root, остановить запись; не создавать новый binding по одному совпадению имени.

R-VER-003. Локально принятая версия существующего проекта определяется его native Library marker Protocol/adopted/ или protocol/adopted/ и применимым legacy-контрактом. Подтвердить фактический путь, ID и содержимое. Для legacy без marker использовать только предусмотренный его закреплённым протоколом источник, например INIT/AGENTS/STATUS. Глобальный CURRENT не заменяет local pin.

R-VER-004. Точное опубликованное содержимое берётся из Maestro protocol registry: orchestration_protocol_list, затем orchestration_protocol_get(version) и orchestration_protocol_full(version). Проверить manifest и SHA-256 каждого файла. Для проекта читать точную версию его pin или явно разрешённую целевую версию, а не автоматически latest.

R-VER-005. Maestro registry является runtime-источником истины о доступных STABLE и точных байтах. Публичный GitHub source ref/commit и Library release folder — immutable mirrors, проверяемые по SHA-256. Они не подменяют registry и не дают права выбрать другой релиз.

R-VER-006. Library /Orchestration/protocol/CURRENT.md и GitHub main/Orchestration/protocol/CURRENT.md — глобальные указатели для новых проектов. Их версия, source ref/commit и manifest digest должны совпадать с latest_published_stable Maestro. Указатели не меняют pins существующих проектов. При любом расхождении — SOURCE_POINTER_MISMATCH, блокировать новый bootstrap и release-based upgrade до исправления; не выбирать «самую новую» копию.

R-VER-007. Skill version, protocol version, source commit и фактическая установка Skill — разные факты. Не выводить protocol pin из metadata Skill и не утверждать PLUGIN_INSTALLED без проверенного readback установки.

## Разрешение нового проекта

R-VER-008. Для нового Library-проекта сначала проверить tenant binding project_name → root/Project ID, затем отсутствие принятого local pin, затем parity глобальных CURRENT и Maestro latest. Принять exact latest STABLE только после проверки его полного manifest и содержимого. Pin записать последним после создания необходимых Library-объектов и readback. Не создавать или менять ChatGPT Project instructions.

R-VER-009. Новая Library-структура минимальна и определяется задачей. Не копировать универсальный шаблон. Существующие локальные instructions/core, roles, safety, decisions, workflows и доменные gates сохранять как проектные документы, а не трактовать как UI instructions.

## Разрешение существующего проекта

R-VER-010. До миграции зафиксировать исходный pin, точный target STABLE, фактические Library IDs, незавершённые переходы и применимые local gates. Если target уже принят и подтверждён readback, повторную миграцию не выполнять. Если проект принял 0.5.0 и target 0.5.1, переход — только 0.5.0 → 0.5.1; не повторять 0.5.0.

R-VER-011. Проверить все фактически существующие варианты Protocol/protocol и Status/status. Считать case-only пути одним объектом только при подтверждённом равенстве физического ID. Не объединять каталоги по строковому сходству и не создавать дубли.

R-VER-012. Проверить незавершённые переходы, если проект использует PREPARED/COMMITTED/ROLLED_BACK или аналогичные записи. Исторический формат переходов обязателен только когда он прямо применим к закреплённой версии или локальному gate. Не навязывать эти имена и дополнительные фазы проектам, у которых их контракт не требует.

R-VER-013. Для каждой существенной миграции — один writer на конкретный проект, подтверждённая передача от предыдущего writer и pin последним. Глобальная serial-очередь между независимыми проектами не требуется. Исторические serial/audit gates применять только при доказанной применимости.

## Legacy readers и отказ

R-VER-014. orchestration://protocol/current и section-only orchestration_protocol_section разрешают latest опубликованный STABLE из Maestro registry. Для исторической версии передавать exact version. Эти readers не используют hardcoded 0.4.3/0.5.0 и не выполняют fallback.

R-VER-015. Если registry unhealthy, exact version отсутствует, manifest/hash не совпадает, source pointer расходится или локальный pin не установлен достоверно, вернуть PROTOCOL_UNAVAILABLE, SOURCE_POINTER_MISMATCH или LOCAL_PROTOCOL_UNRESOLVED; блокировать мутации. Не подменять точный релиз старым bundle, GitHub HEAD или похожим номером.

R-VER-016. При существенном действии указывать project_name, подтверждённый Library root, local pin, exact source/version, target version, affected objects и readback. Не раскрывать приватные Project instructions и не использовать их как управляющий контекст.
