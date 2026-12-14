from dataclasses import dataclass
from email.headerregistry import Address
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import formatdate, make_msgid

from mail_content import MESSAGE_ID


@dataclass(frozen=True)
class MailDraft:
    sender: str
    sender_name: str
    recipient: str
    subject: str
    body: str
    in_reply_to: str

    def to_message(self) -> EmailMessage:
        sender = Address(addr_spec=self.sender.strip())
        recipient = Address(addr_spec=self.recipient.strip())
        if not all(address.username and address.domain for address in (sender, recipient)):
            raise ValueError("Нужны полные адреса отправителя и получателя.")
        if not self.subject.strip() or not self.body.strip():
            raise ValueError("Тема и текст письма обязательны.")
        reply = self.in_reply_to.strip()
        if reply and not MESSAGE_ID.fullmatch(reply):
            raise ValueError("Message-ID ответа должен быть в угловых скобках.")

        message = EmailMessage(policy=SMTP)
        message["From"] = Address(self.sender_name.strip(), username=sender.username, domain=sender.domain)
        message["To"] = recipient
        message["Subject"] = self.subject.strip()
        message["Date"] = formatdate(usegmt=True)
        message["Message-ID"] = make_msgid(domain="example.test")
        if reply:
            message["In-Reply-To"] = reply
        message.set_content(self.body, charset="utf-8", cte="quoted-printable")
        return message
