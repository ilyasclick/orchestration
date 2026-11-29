---
name: orchestration
description: Управление проектами, ветками и версиями Orchestration в обычном ChatGPT. Установка и обновление через Plugin Manager; Library хранит состояние проектов.
license: Proprietary. See LICENSE
metadata:
  author: ilyasclick
  version: "0.3.0"
---

# Orchestration

Определи подтверждённый PROJECT_ROOT и local pin. Следуй точному принятому протоколу: [BUNDLED-PROTOCOL.md](references/BUNDLED-PROTOCOL.md) содержит STABLE 0.5.0, [HISTORY.md](references/HISTORY.md) — карту исторических STABLE. Для нового проекта используй опубликованный подтверждённый STABLE. Не подменяй pin глобальным релизом или версией Skill.

Для намерения пользователя используй [COMMANDS.md](references/COMMANDS.md). Нормы, маршрут чтения, права, revision/rollback и evidence — только в точном протоколе. Для нового folder-first проекта применяй его раздел 03; для legacy — собственный контракт. Не требуй сервера, CLI или GitHub-коннектора.

При недоступной штатной операции назови блокер; UI выполняет пользователь, если инструмент отсутствует. Установка и обновление описаны в [DISTRIBUTION.md](references/DISTRIBUTION.md). Не заявляй неподтверждённое действие.
