from datetime import UTC, datetime, timedelta
from ipaddress import IPv4Address
from socketserver import StreamRequestHandler, TCPServer
from ssl import PROTOCOL_TLS_SERVER, SSLContext
from threading import Thread
from uuid import uuid4

from apps.notifications.contracts import DeliveryOutcome
from apps.notifications.provider_settings import SMTP_EMAIL_BACKEND, EmailSettings, SMSSettings
from apps.notifications.registry import build_registry, provider_for_route
from apps.notifications.rendering import EmailTemplate, render_email
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID


def test_production_smtp_route_submits_over_authenticated_verified_tls(
    settings, monkeypatch, tmp_path
):
    """Exercise Django's real SMTP client against a loopback TLS test server."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "ServiceFlow loopback SMTP")])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(minutes=5))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(IPv4Address("127.0.0.1"))]), critical=False
        )
        .sign(key, hashes.SHA256())
    )
    cert_path = tmp_path / "certificate.pem"
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_path = tmp_path / "private.pem"
    key_path.touch(mode=0o600)
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    tls = SSLContext(PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert_path, key_path)
    monkeypatch.setenv("SSL_CERT_FILE", str(cert_path))
    login, messages = [], []

    class SmtpHandler(StreamRequestHandler):
        def handle(self):
            self.wfile.write(b"220 test ESMTP\r\n")
            while command := self.rfile.readline():
                if command.startswith(b"ehlo "):
                    reply = b"250-localhost\r\n250 AUTH PLAIN\r\n"
                elif command.startswith(b"AUTH PLAIN "):
                    login.append(command)
                    reply = b"235 authenticated\r\n"
                elif command == b"data\r\n":
                    self.wfile.write(b"354 send message\r\n")
                    lines = []
                    while (line := self.rfile.readline()) not in (b".\r\n", b""):
                        lines.append(line)
                    messages.append(b"".join(lines))
                    reply = b"250 accepted\r\n"
                elif command == b"quit\r\n":
                    self.wfile.write(b"221 goodbye\r\n")
                    return
                else:
                    reply = b"250 ok\r\n"
                self.wfile.write(reply)

    with TCPServer(("127.0.0.1", 0), SmtpHandler) as server:
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            settings.EMAIL_ENABLED = True
            settings.NOTIFICATION_PROVIDERS = build_registry(
                mode="production",
                project_root=tmp_path,
                sms=SMSSettings(False, ""),
                email=EmailSettings(
                    True,
                    SMTP_EMAIL_BACKEND,
                    tmp_path,
                    host="127.0.0.1",
                    port=server.server_address[1],
                    username="smtp-test",
                    password="synthetic-credential",
                    use_ssl=True,
                    timeout=2,
                    from_address="sender@example.org",
                ),
                retained=[],
                legacy_pins={},
            )
            route = settings.NOTIFICATION_PROVIDERS.defaults["email"].route
            message = render_email(
                delivery_id=uuid4(),
                destination="recipient@example.invalid",
                template=EmailTemplate.VERIFY_EMAIL_OWNER,
                locale="en",
                app_name="ServiceFlow",
                code="012345",
                expiration_minutes=5,
            )
            assert provider_for_route(route).send(message) == DeliveryOutcome.ACCEPTED
        finally:
            server.shutdown()
            thread.join(timeout=3)
    assert len(login) == len(messages) == 1
    assert b"To: recipient@example.invalid" in messages[0]
    assert b"012345" in messages[0]
