"""A mail server that keeps what it gets and sends nothing on. Run it alone for the browser test:

python -m tests.fake_smtp 1025 mail.txt
"""

import email
import socketserver
import sys
import threading
from email import policy
from email.message import EmailMessage


class _Handler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        self.wfile.write(b"220 fake\r\n")
        while line := self.rfile.readline():
            command = line.strip().upper()
            if command.startswith(b"RCPT") and self.server.refuse in line:
                self.wfile.write(b"550 no such mailbox\r\n")
            elif command.startswith(b"MAIL") and self.server.busy:
                self.wfile.write(b"451 try later\r\n")
            elif command == b"DATA":
                self.wfile.write(b"354 go on\r\n")
                lines = []
                while (part := self.rfile.readline()) != b".\r\n":
                    lines.append(part.removeprefix(b".") if part.startswith(b"..") else part)
                self.server.keep(b"".join(lines))
                self.wfile.write(b"250 ok\r\n")
            elif command == b"QUIT":
                self.wfile.write(b"221 bye\r\n")
                return
            else:
                self.wfile.write(b"250 ok\r\n")


class FakeSmtp(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, port: int = 0, path: str | None = None):
        super().__init__(("127.0.0.1", port), _Handler)
        self.mails: list[EmailMessage] = []
        self.refuse, self.busy, self.path = b"nobody@", False, path

    @property
    def port(self) -> int:
        return self.server_address[1]

    def keep(self, data: bytes) -> None:
        mail = email.message_from_bytes(data, policy=policy.default)
        self.mails.append(mail)
        if self.path:
            with open(self.path, "a") as out:
                out.write(f"To: {mail['To']}\nSubject: {mail['Subject']}\n{mail.get_content()}\n=====\n")

    def start(self) -> "FakeSmtp":
        threading.Thread(target=self.serve_forever, daemon=True).start()
        return self


if __name__ == "__main__":
    FakeSmtp(int(sys.argv[1]), sys.argv[2]).serve_forever()
