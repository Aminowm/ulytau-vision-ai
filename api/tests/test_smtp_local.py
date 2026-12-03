"""M6: доставка во внешний канал через ЛОКАЛЬНЫЙ тестовый SMTP-сервер (aiosmtpd на 127.0.0.1).

Настоящие письма не отправляются: сервер принимает сообщения в память теста. Проверяются STARTTLS
с проверкой сертификата, авторизация только после TLS, содержимое письма Y и P, отказ без
понижения до открытого текста при недоверенном сертификате и стабильный Message-ID при повторе.
"""
import email
import shutil
import socket
import subprocess
from datetime import timedelta
from email import policy

import pytest

aiosmtpd = pytest.importorskip("aiosmtpd")
from aiosmtpd.controller import Controller  # noqa: E402
from aiosmtpd.smtp import AuthResult, LoginPassword  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import Delivery  # noqa: E402
from app.services import delivery  # noqa: E402
from tests.conftest import T0, event, evidence, make_zone, post_events  # noqa: E402

pytestmark = pytest.mark.skipif(shutil.which("openssl") is None, reason="нужен openssl для тестового сертификата")
USER, PASSWORD = "uv-mailer", "local-smtp-pass-1"


class Sink:
    def __init__(self):
        self.messages = []

    async def handle_DATA(self, server, session, envelope):
        self.messages.append((envelope.mail_from, list(envelope.rcpt_tos), envelope.content, session.ssl is not None))
        return "250 OK"


def _auth(server, session, envelope, mechanism, data):
    ok = isinstance(data, LoginPassword) and data.login == USER.encode() and data.password == PASSWORD.encode()
    return AuthResult(success=ok)


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture()
def smtp_server(tmp_path, monkeypatch):
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(cert),
                    "-days", "1", "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1"],
                   check=True, capture_output=True)
    import ssl

    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.load_cert_chain(cert, key)
    sink, port = Sink(), _free_port()
    ctl = Controller(sink, hostname="127.0.0.1", port=port, tls_context=ctx, require_starttls=True,
                     authenticator=_auth, auth_required=True, auth_require_tls=True, ready_timeout=15)
    ctl.start()
    for k, v in {"UV_SMTP_HOST": "127.0.0.1", "UV_SMTP_PORT": str(port), "UV_SMTP_STARTTLS": "true",
                 "UV_SMTP_SSL": "false", "UV_SMTP_USER": USER, "UV_SMTP_PASSWORD": PASSWORD,
                 "UV_SMTP_FROM": "noreply@example.com"}.items():
        monkeypatch.setenv(k, v)
    get_settings.cache_clear()
    delivery.set_transport(None)  # настоящий SMTP-клиент приложения
    yield sink, cert, monkeypatch
    ctl.stop()
    get_settings.cache_clear()


def _parse(raw: bytes):
    return email.message_from_bytes(raw, policy=policy.default)


def test_yellow_card_is_delivered_over_starttls_with_auth(clients, smtp_server):
    sink, cert, mp = smtp_server
    mp.setenv("SSL_CERT_FILE", str(cert))  # доверяем только сертификату тестового сервера
    admin = clients["admin"]
    admin.post("/api/v1/recipients", json={"name": "Инспектор", "module": "yellow", "address": "inspector@example.com"})
    z = make_zone(admin, "cam-y-01", name="Остановка «Центр»")["id"]
    det, fix = evidence(at=T0 + timedelta(minutes=2)), evidence(at=T0 + timedelta(minutes=3))
    post_events(admin, event("visit.entered", zone=z, visit="sm-1"),
                event("yellow.detected", zone=z, visit="sm-1", at=T0 + timedelta(minutes=2), evidence_list=[det]),
                event("yellow.fixed", zone=z, visit="sm-1", at=T0 + timedelta(minutes=3), evidence_list=[fix]))
    db = SessionLocal()
    assert delivery.process_due(db) == 1
    assert len(sink.messages) == 1
    mail_from, rcpts, raw, tls = sink.messages[0]
    assert tls, "письмо принято только после STARTTLS"
    assert mail_from == "noreply@example.com" and rcpts == ["inspector@example.com"]
    msg = _parse(raw)
    body = msg.get_body(("plain", "html")).get_content()
    assert "123ABC02" in msg["Subject"] + body
    assert "Остановка «Центр»" in body and "https://demo.example/yellow/violations/" in body
    jpegs = [p for p in msg.iter_attachments() if p.get_content_type() == "image/jpeg"]
    # ТЗ Y §4.2 (исправление Codex eb95dde/1f863ed): кадры обоих моментов — обнаружения и фиксации
    assert [j.get_filename() for j in jpegs] == [f"frame-{det['evidence_id']}.jpg", f"frame-{fix['evidence_id']}.jpg"]
    d = db.query(Delivery).one()
    assert d.status == "sent" and d.attempts == 1 and msg["Message-ID"]
    db.close()


def test_parking_record_letter_has_amount_and_frames(clients, smtp_server):
    sink, cert, mp = smtp_server
    mp.setenv("SSL_CERT_FILE", str(cert))
    admin = clients["admin"]
    admin.post("/api/v1/recipients", json={"name": "Получатель", "module": "parking", "address": "p@example.com"})
    z = make_zone(admin, "cam-p-01")["id"]
    entry, exit_ = evidence(at=T0), evidence(at=T0 + timedelta(minutes=76))
    dur = 76 * 60_000
    post_events(admin,
                event("visit.entered", camera="cam-p-01", zone=z, visit="sp-1", evidence_list=[entry]),
                event("parking.session_closed", camera="cam-p-01", zone=z, visit="sp-1", at=T0 + timedelta(minutes=76),
                      evidence_list=[exit_], payload={
                          "entry_at": "2026-11-28T04:00:00Z", "exit_at": "2026-11-28T05:16:00Z", "duration_ms": dur,
                          "real_duration_ms": dur, "paid_ms": dur - 15 * 60_000, "amount_kzt": 200,
                          "tariff": {"free_ms": 15 * 60_000, "rate_kzt": 100, "version": 1}}))
    db = SessionLocal()
    delivery.process_due(db)
    assert len(sink.messages) == 1
    msg = _parse(sink.messages[0][2])
    body = msg.get_body(("plain", "html")).get_content()
    assert "200" in body and "₸" in body
    assert len([p for p in msg.iter_attachments() if p.get_content_type() == "image/jpeg"]) == 2
    db.close()


def test_untrusted_certificate_fails_without_plaintext_fallback(clients, smtp_server):
    sink, _cert, mp = smtp_server
    mp.delenv("SSL_CERT_FILE", raising=False)  # самоподписанный сертификат сервера не доверен
    admin = clients["admin"]
    admin.post("/api/v1/recipients", json={"name": "S", "module": "yellow", "address": "s@example.com"})
    z = make_zone(admin, "cam-y-01")["id"]
    post_events(admin, event("visit.entered", zone=z, visit="sm-2"), event("yellow.detected", zone=z, visit="sm-2"),
                event("yellow.fixed", zone=z, visit="sm-2"))
    db = SessionLocal()
    delivery.process_due(db)
    d = db.query(Delivery).one()
    assert d.status == "failed" and "SSL" in (d.last_error or "")
    assert sink.messages == []  # письмо не ушло открытым текстом
    first_id = delivery.build_message(db, d)["Message-ID"]
    # после исправления доверия повтор уходит с тем же Message-ID (получатель распознает дубль)
    mp.setenv("SSL_CERT_FILE", str(_cert))
    d.next_attempt_at = d.next_attempt_at - timedelta(hours=1)
    db.commit()
    delivery.process_due(db)
    db.refresh(d)
    assert d.status == "sent" and d.attempts == 2
    assert _parse(sink.messages[0][2])["Message-ID"] == first_id
    db.close()


def test_wrong_smtp_password_is_reported(clients, smtp_server):
    sink, cert, mp = smtp_server
    mp.setenv("SSL_CERT_FILE", str(cert))
    mp.setenv("UV_SMTP_PASSWORD", "wrong-password")
    mp.setenv("UV_SMTP_TIMEOUT_S", "3")  # тестовый сервер задерживает ответ на неверный пароль
    get_settings.cache_clear()
    admin = clients["admin"]
    admin.post("/api/v1/recipients", json={"name": "S", "module": "yellow", "address": "s@example.com"})
    z = make_zone(admin, "cam-y-01")["id"]
    post_events(admin, event("visit.entered", zone=z, visit="sm-3"), event("yellow.detected", zone=z, visit="sm-3"),
                event("yellow.fixed", zone=z, visit="sm-3"))
    db = SessionLocal()
    delivery.process_due(db)
    d = db.query(Delivery).one()
    assert d.status == "failed" and d.last_error
    assert "wrong-password" not in d.last_error  # секрет не попадает в статус
    assert sink.messages == []
    db.close()


def test_cli_test_mail_goes_through_starttls(smtp_server, capsys):
    from app.cli import main

    sink, cert, mp = smtp_server
    mp.setenv("SSL_CERT_FILE", str(cert))
    assert main(["send-test-mail", "team@example.com"]) == 0
    _from, rcpts, raw, tls = sink.messages[0]
    assert tls and rcpts == ["team@example.com"]
    assert "проверка канала" in _parse(raw)["Subject"]
    assert USER not in capsys.readouterr().out and PASSWORD not in raw.decode(errors="ignore")


def test_password_file_and_recipient_allowlist(clients, smtp_server, tmp_path):
    from app.cli import main

    sink, cert, mp = smtp_server
    mp.setenv("SSL_CERT_FILE", str(cert))
    pw = tmp_path / "smtp.pw"
    pw.write_text(PASSWORD + "\n")
    mp.delenv("UV_SMTP_PASSWORD")          # секрета нет в окружении — только путь к файлу
    mp.setenv("UV_SMTP_PASSWORD_FILE", str(pw))
    mp.setenv("UV_SMTP_ALLOWED_RECIPIENTS", "Team@Example.com")
    get_settings.cache_clear()
    assert main(["send-test-mail", "other@example.com"]) == 2 and sink.messages == []
    admin = clients["admin"]
    admin.post("/api/v1/recipients", json={"name": "Команда", "module": "yellow", "address": "team@example.com"})
    admin.post("/api/v1/recipients", json={"name": "Чужой", "module": "yellow", "address": "stranger@example.com"})
    z = make_zone(admin, "cam-y-01")["id"]
    post_events(admin, event("visit.entered", zone=z, visit="al-1"), event("yellow.detected", zone=z, visit="al-1"),
                event("yellow.fixed", zone=z, visit="al-1"))
    db = SessionLocal()
    delivery.process_due(db)
    by = {d.address: d for d in db.query(Delivery)}
    assert by["team@example.com"].status == "sent" and by["stranger@example.com"].status == "failed"
    assert by["stranger@example.com"].last_error == "recipient_not_allowed"
    assert [m[1] for m in sink.messages] == [["team@example.com"]]   # чужому — ничего
    db.close()
