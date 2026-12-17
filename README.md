# Демо входящих писем

## Локальный запуск

В корне проекта и в `mail-arrival-demo/` скопировать `.env.example` в `.env`. В обоих файлах задать одинаковый `DOVEADM_PASSWORD`.

Оба сервиса запускаются из корня проекта в любом порядке.

**Dovecot** — `docker compose up -d`.

**Приложение** — выбрать один вариант. В `mail-arrival-demo/.env` оставить активным только соответствующий `DOVEADM_URL`.

| Среда | `DOVEADM_URL` | Команда запуска |
| --- | --- | --- |
| Docker Desktop | `http://host.docker.internal:18080/doveadm/v1` | `docker compose -f mail-arrival-demo/compose.yaml up -d --build` |
| Docker Engine на Linux | `http://127.0.0.1:18080/doveadm/v1` | `docker compose -f mail-arrival-demo/compose.linux.yaml up -d --build` |

Открыть [доску](http://127.0.0.1:8001) и дождаться статуса «Ожидаем новые письма».

Для проверки нажать «Создать письмо». Отправитель — `maria@smartchoice.example`, тема — «Приёмка», текст — «По договору ДГ-2026-001 готовы к приёмке». В колонке «Разобрано» появится проект «Личный кабинет».

[REST-мэтчинг письма с проектами CRM](mail-arrival-demo/README.md#rest-мэтчинг) · [Удалённый Dovecot и остановка контейнеров](mail-arrival-demo/README.md)
