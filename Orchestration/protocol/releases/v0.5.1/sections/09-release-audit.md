# 09. Релиз и независимый аудит

## Подготовка кандидата

R-REL-001. До freeze определить точный состав всех модулей, их принадлежность, применимость, изменения относительно базы и измеримые сценарии приёмки.

R-REL-002. Кандидат фиксируется отдельным неизменяемым путём и exact digest. Исторические STABLE/draft не перезаписываются. Для публичной публикации зафиксировать immutable source commit; mutable branch/ref используется только как проверяемый locator.

R-REL-003. Публиковать полную применимую метрику: UTF-8 bytes, Unicode code points с пробелами и LF, H1–H6, sections, normative IDs, list items, changed modules и changed bytes.

R-REL-004. Метрики считать по детерминированному allowlist, каждый путь один раз. Не выдавать размер delta-файла за размер полного протокола.

R-REL-005. Зафиксировать SHA-256 каждого файла, release manifest и детерминированный digest списка файлов. Manifest не включает собственный hash рекурсивно.

## Проверка релиза

R-REL-006. Статические проверки текста, focused regressions и реальные операции ChatGPT/Library разделять. Для каждого сценария фиксировать вход, ожидаемое и наблюдаемое, разрешение и PASS/FAIL/NOT_VERIFIED.

R-REL-007. Критические проверки включают exact version resolution, local pin preservation, отсутствие fallback, historical reads, pointer parity, template absence в новом релизе, conversion deprecation, command routing, partial move, конкурирующие writers, неопределённую доставку, мониторинг без согласия и старые версии.

R-REL-008. Независимый аудитор работает в отдельном контексте, не является автором release payload и не редактирует проверяемые файлы. Аудитор получает exact manifest SHA-256 и payload digest; проверяет все разделы, template, manifest, registry/resolver, Skill route, conversion/command routes, тесты, rollback и compatibility. Личность и независимость подтверждаются, а не предполагаются.

R-REL-009. Для публикации STABLE обязателен независимый AUDIT_PASS exact release digest. AUDIT_FAIL, NOT_READY, INDEPENDENCE_UNVERIFIED и незакрытые critical findings блокируют выпуск. Owner waiver не превращает FAIL в PASS. Исправления создают новую immutable revision и требуют аудита нового digest.

R-REL-010. Независимый аудит самого релиза и аудит рутинной миграции — разные gates. Релизный аудит обязателен для нового STABLE. Аудит отдельной миграции не обязателен по умолчанию; он проводится только при доказанном применимом historical/local/domain/legal/safety gate.

R-REL-011. Release rollback должен восстанавливать предыдущие registry/source/runtime bytes и указатели без изменения исторических STABLE. До переключения сохранить точный backup, SHA-256 и процедуру восстановления; после deployment выполнить live readback и health.

## Публикация

R-REL-012. До публикации владелец разрешает exact version и область. Публичный репозиторий может содержать только общий protocol/Skill/package source; tenant bindings, Project IDs, private Library paths, chat IDs, owner data и operational evidence туда не включать.

R-REL-013. Порядок публикации: immutable source commit и manifest → проверка точных файлов → согласованные GitHub/Library global pointers → Maestro registry latest switch → live list/get/full/health readback → final parity. До parity не запускать новые bootstrap или миграции.

R-REL-014. Не заявлять публикацию по созданию commit/branch или записи в очередь. Подтверждать точный source commit, registry contents, pointer parity, live health и hash readback.

R-REL-015. Публикация нового STABLE не меняет local pins существующих проектов, не создаёт чаты миграции и не меняет Project settings. Каждый PROJECT_UPGRADE требует отдельного owner authorization для конкретного проекта.
