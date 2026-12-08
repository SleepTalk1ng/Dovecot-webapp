import argparse
import random
import subprocess
import sys
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import formatdate, make_msgid
from pathlib import Path


ROOT = Path(__file__).resolve().parent
RECIPIENT = "demo@example.test"
DOVEADM = ["docker", "compose", "-f", str(ROOT / "compose.yaml"), "exec", "-T", "dovecot", "doveadm"]


def project_update():
    number = f"PRJ-{random.randrange(10**8):08d}"
    subject_suffix, update, request = random.choice([
        (
            "уточнение сроков",
            "Мы обновили план работ после разговора с командой.",
            "Подтвердите, пожалуйста, когда можно показать первый результат.",
        ),
        (
            "согласование сметы",
            "Мы пересчитали стоимость работ с учётом последних изменений.",
            "Посмотрите, пожалуйста, можно ли отправить смету на согласование.",
        ),
        (
            "готовность к проверке",
            "Команда закончила текущий этап и подготовила результаты для проверки.",
            "Сообщите, пожалуйста, кто сможет принять работу на этой неделе.",
        ),
    ])
    return (
        f"Проект {number}: {subject_suffix}",
        f"Здравствуйте!\n\nНомер проекта: {number}\n\n{update}\n{request}\n\nКоманда проектов\n",
    )


TEMPLATES = {"project-update": project_update}


def create_message(message_type):
    subject, body = TEMPLATES[message_type]()
    message = EmailMessage(policy=SMTP)
    message["From"] = "Команда проектов <projects@example.test>"
    message["To"] = RECIPIENT
    message["Subject"] = subject
    message["Date"] = formatdate(usegmt=True)
    message["Message-ID"] = make_msgid(domain="example.test")
    message.set_content(body, charset="utf-8")
    return message


def main():
    parser = argparse.ArgumentParser(description="Добавить тестовое письмо в flatcurve-demo.")
    parser.add_argument("--type", choices=TEMPLATES, default="project-update", help="Шаблон письма.")
    args = parser.parse_args()
    message = create_message(args.type)
    message_id = str(message["Message-ID"])

    try:
        subprocess.run(
            [*DOVEADM, "save", "-u", RECIPIENT, "-m", "INBOX"],
            cwd=ROOT, input=message.as_bytes(), check=True,
        )
    except (OSError, subprocess.CalledProcessError) as error:
        print(f"Не удалось сохранить письмо: {error}", file=sys.stderr)
        return 1

    print(f"Сохранено в INBOX ящика {RECIPIENT}: {message['Subject']}")
    print(f"Message-ID: {message_id}")

    try:
        result = subprocess.run(
            [*DOVEADM, "search", "-u", RECIPIENT, "mailbox", "INBOX", "HEADER", "Message-ID", message_id],
            cwd=ROOT, stdout=subprocess.PIPE, encoding="utf-8", check=True,
        )
        matches = result.stdout.splitlines()
        if len(matches) != 1 or len(matches[0].split()) != 2:
            raise ValueError("ожидалось одно совпадение по Message-ID")
        _, uid = matches[0].split()
        print(f"UID: {uid}")
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"Письмо сохранено, получить UID не удалось: {error}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
