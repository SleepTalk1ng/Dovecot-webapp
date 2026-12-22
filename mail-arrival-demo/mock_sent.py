"""Создать копию исходящего письма в локальном Dovecot без отправки по SMTP."""

import argparse
import sys
from email.errors import MessageError

from doveadm import Doveadm, DoveadmError
from mail_arrival import MailboxWriteError, MailDraft


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--to", default="maria@smartchoice.example", help="Адрес получателя.")
    parser.add_argument("--subject", default="Проверка исходящего письма", help="Тема письма.")
    parser.add_argument("--body", default="Подтверждаем приёмку по договору ДГ-2026-001.", help="Текст письма.")
    args = parser.parse_args()
    local, _, domain = args.to.strip().rpartition("@")
    if not local or not domain:
        parser.error("Укажите полный адрес получателя в --to, например maria@smartchoice.example.")

    try:
        client = Doveadm()
        if not client.demo_delivery:
            parser.error("Для проверки нужен локальный Dovecot и ящик demo@example.test.")
        message = MailDraft(
            sender=client.user, sender_name="", recipient=args.to,
            subject=args.subject, body=args.body, in_reply_to="",
        ).to_message()
    except (DoveadmError, MessageError, ValueError) as error:
        parser.error(str(error))

    print(f"Message-ID: {message['Message-ID']}", flush=True)
    try:
        client.save_message("Sent", message)
    except MailboxWriteError as error:
        print(f"{error} Проверьте DOVEADM_URL, пароль и папку Sent.", file=sys.stderr)
        return 1

    print(f"Сохранено в Sent ящика {client.user}. SMTP не использовался.")
    print("В CRM проверьте событие message.sent с этим Message-ID.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
