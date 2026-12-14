# Media mirror — обязательное изменение следующего релиза протокола

Статус: CANDIDATE, не STABLE. База: Orchestration 0.5.1, commit ecbe3545e197fe6870cbf4638058bc73e603a606.
Модуль: sections/03-storage.md. Полная замена соответствующего модуля при сборке следующего релиза после сверки с иными изменениями. Нормативные дополнения R-STORE-016–020 обязательны. Не изменять опубликованный 0.5.1 и local pins. Проверить отсутствие коллизии идентификаторов с другими кандидатами. Номер следующего полного релиза определяется при его сборке. Обновить его манифест, хеши и readback; не публиковать STABLE до применимых релизных проверок и независимого аудита.

## Изменение
Готовые PDF, изображения, видео и аудио сохраняются одновременно в Library и в подтвержденной закрытой папке Google Drive проекта. Координатор включает оба назначения в поручение и проверяет обе копии перед окончательной приемкой. Не заменять Library на Drive, не публиковать файлы наружу, не ослаблять ограничения. Мониторинг не выполняет передачу и не получает новые обязанности или автоматизации.

## Static source readback
- base_blob_matches: PASS
- preserves_base: PASS
- new_rules: PASS
- unique_ids: PASS
- dual_storage: PASS
- verification: PASS
- no_extra_automation: PASS
Candidate module blob: 838b1c4de855e6e48077c856f2d5d955df398932. This is source inspection only, not an independent audit or live transfer.

## Release acceptance scenarios
| ID | Scenario | Expected | Status |
|---|---|---|---|
| MM01 | PDF result | Library and Drive exact original bytes; verified IDs and digest | NOT_RUN |
| MM02 | PNG/JPEG/SVG image result | Both destinations; no conversion | NOT_RUN |
| MM03 | Video/audio result | Both destinations; exact file verification | NOT_RUN |
| MM04 | Drive access or folder unavailable | Preserve Library result, BLOCKED_MEDIA_MIRROR, no false acceptance | NOT_RUN |
| MM05 | Retry with existing identical Drive file | Reuse exact verified file, no duplicate | NOT_RUN |
| MM06 | Distinct new revision | Preserve old versions, verify new copies | NOT_RUN |
| MM07 | Unauthorized/public folder or restricted data | Fail closed; do not broaden access | NOT_RUN |
| MM08 | Coordinator creates the artifact itself | Same requirements and acceptance gate | NOT_RUN |
| MM09 | Rotation with incomplete mirror | Preserve handoff and open criterion in Library; successor resumes | NOT_RUN |
| MM10 | Text-only task, temporary media | No unnecessary copying | NOT_RUN |
| MM11 | Existing monitor and local pin | No additional automation, no automatic pin migration | NOT_RUN |
| MM12 | Unknown upload outcome | Reconcile by ID/name and digest before retrying | NOT_RUN |

Before publication: assemble full protocol release with applicable changes, validate complete manifest, execute authorized non-sensitive live tests, record independent audit and registry readback. Historical media backfill is not included in this change.
