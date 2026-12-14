# Удалённый Dovecot

Локальный Dovecot и корневой `.env` не требуются. На сервере должен быть доступен Doveadm по HTTPS.

1. Скопировать `mail-arrival-demo/.env.example` в `mail-arrival-demo/.env`.
2. Оставить один `DOVEADM_URL` с адресом сервера, например `https://mail.example.com:18080/doveadm/v1`. Указать `DOVEADM_USER`, `DOVEADM_PASSWORD` и адрес ящика `DEFAULT_MAIL_USER`.
3. Из корня проекта запустить приложение на любой ОС.

```sh
docker compose -f mail-arrival-demo/compose.yaml up -d --build
```

[Доска](http://127.0.0.1:8001) · [API](http://127.0.0.1:8001/docs) · [Локальный запуск](../README.md)

## Остановка

В команде запуска соответствующего сервиса заменить `up -d --build` или `up -d` на `down`. Почта локального Dovecot останется в томе.
