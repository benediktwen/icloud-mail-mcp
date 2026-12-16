"""
Tests for mail signatures in drafts. Signature files here are fictitious.
"""
import base64
import email
from email import policy
from email.mime.text import MIMEText

import pytest

from icloud_mail_mcp import reply_builder as rb
from icloud_mail_mcp import signatures as sg

OWN = {"me@example.com"}
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8DwHwAFAAH/iZk9HQAAAABJRU5ErkJggg=="
)


def _mailsignature(body_extra: str) -> bytes:
    """A signature file in Apple Mail's format (MIME header + HTML)."""
    html = (
        '<html><head><meta charset="utf-8"></head><body style="word-wrap:break-word">'
        '<table role="presentation"><tr><td><img src="data:image/png;base64,'
        + base64.b64encode(PNG).decode()
        + '" width="40"></td><td><div style="font-weight:600">Erika Muster</div>'
        f'<div><a href="mailto:erika@example.com">erika@example.com</a>{body_extra}</div>'
        "</td></tr></table></body></html>"
    )
    return (
        "Content-Transfer-Encoding: 7bit\nContent-Type: text/html;\n\tcharset=utf-8\n"
        "Message-Id: <11111111-2222-3333-4444-555555555555>\nMime-Version: 1.0\n\n" + html
    ).encode()


@pytest.fixture
def sig_dir(tmp_path, monkeypatch):
    (tmp_path / "Brand - Mail Web - 11111111-2222-3333-4444-555555555555.mailsignature").write_bytes(
        _mailsignature("")
    )
    (tmp_path / "Brand - Mail Web Phone - 66666666-7777-8888-9999-000000000000.mailsignature").write_bytes(
        _mailsignature(' · <a href="tel:+490000000">+49 000 0000</a>')
    )
    (tmp_path / "notes.txt").write_text("ignored")
    monkeypatch.setenv("MAIL_SIGNATURES_DIR", str(tmp_path))
    monkeypatch.setenv("MAIL_SIGNATURE_DEFAULT", "Brand - Mail Web")
    return tmp_path


def test_names_without_uuid(sig_dir):
    assert sorted(sg.available()) == ["Brand - Mail Web", "Brand - Mail Web Phone"]


def test_resolve_default_phone_none_and_errors(sig_dir, monkeypatch):
    assert sg.resolve("").name == "Brand - Mail Web"
    assert sg.resolve("phone").name == "Brand - Mail Web Phone"
    assert sg.resolve("brand - mail web phone").name == "Brand - Mail Web Phone"
    assert sg.resolve("none") is None
    with pytest.raises(ValueError, match="Available"):
        sg.resolve("fax")
    with pytest.raises(ValueError, match="ambiguous"):
        sg.resolve("web")
    monkeypatch.delenv("MAIL_SIGNATURE_DEFAULT")
    assert sg.resolve("") is None


def test_no_directory_means_no_default_signature(monkeypatch):
    monkeypatch.delenv("MAIL_SIGNATURES_DIR", raising=False)
    monkeypatch.delenv("MAIL_SIGNATURE_DEFAULT", raising=False)
    assert sg.resolve("") is None


def test_data_image_becomes_cid_part(sig_dir):
    sig = sg.resolve("")
    assert "data:image" not in sig.html and "cid:sig-" in sig.html
    assert len(sig.images) == 1
    assert "Erika Muster" in sig.text and "<" not in sig.text


def _original():
    msg = MIMEText("<p>Hallo</p><p>Text der Vormail</p>", "html", "utf-8")
    msg["From"] = "Max <max@example.net>"
    msg["To"] = "me@example.com"
    msg["Subject"] = "Frage"
    msg["Date"] = "Mon, 9 Nov 2026 10:00:00 +0100"
    msg["Message-ID"] = "<orig@example.net>"
    return email.message_from_bytes(msg.as_bytes())


def test_reply_signature_between_text_and_quote(sig_dir):
    draft, summary = rb.build_reply(_original(), reply_text="Danke!", own=OWN, signature=sg.resolve("phone"))
    parsed = email.message_from_bytes(draft.as_bytes(), policy=policy.default)
    html = parsed.get_body(("html",)).get_content()
    plain = parsed.get_body(("plain",)).get_content()
    assert html.index("Danke!") < html.index("Erika Muster") < html.index("<blockquote")
    assert "+49 000 0000" in html
    assert plain.index("Danke!") < plain.index("Erika Muster") < plain.index("wrote:")
    related = [p for p in parsed.walk() if p.get_content_type() == "multipart/related"]
    assert related and any((p.get("Content-ID") or "").startswith("<sig-") for p in related[0].iter_parts())
    assert summary["signature"] == "Brand - Mail Web Phone"


def test_reply_without_signature_unchanged(sig_dir):
    draft, summary = rb.build_reply(_original(), reply_text="Danke!", own=OWN, signature=None)
    html = email.message_from_bytes(draft.as_bytes(), policy=policy.default).get_body(("html",)).get_content()
    assert "Erika Muster" not in html and summary["signature"] == ""


def test_new_mail_has_html_and_signature_at_end(sig_dir):
    body = rb.build_new_mail("Hallo Max,\n\nkurze Frage.", signature=sg.resolve(""))
    parsed = email.message_from_bytes(body.as_bytes(), policy=policy.default)
    html = parsed.get_body(("html",)).get_content()
    plain = parsed.get_body(("plain",)).get_content()
    assert html.index("kurze Frage.") < html.index("Erika Muster")
    assert "+49" not in html
    assert plain.startswith("Hallo Max,\n\nkurze Frage.\n\nErika Muster")


def test_new_mail_with_attachment_keeps_signature_image(sig_dir):
    from icloud_mail_mcp.imap_client import _attachment_part

    body = rb.build_new_mail("x", signature=sg.resolve(""))
    body["Subject"] = "Test"
    mixed = rb.wrap_with_attachments(
        body, [_attachment_part({"filename": "a.pdf", "data_base64": "JVBERg==", "content_type": "application/pdf"})]
    )
    parsed = email.message_from_bytes(mixed.as_bytes(), policy=policy.default)
    assert parsed.get_content_type() == "multipart/mixed"
    assert [a.get_filename() for a in parsed.iter_attachments()] == ["a.pdf"]
    assert any((p.get("Content-ID") or "").startswith("<sig-") for p in parsed.walk())
