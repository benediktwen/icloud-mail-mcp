"""Mail signatures for drafts, read from Apple Mail signature files.

Signatures carry personal data (address, phone), so they never live in this
repository. They are files in a directory given by MAIL_SIGNATURES_DIR (on the
server a read-only bind mount):

  * ``*.mailsignature`` — Apple Mail's own format (a MIME text/html part), as
    found in ~/Library/Mail/V10/MailData/Signatures/
  * ``*.html`` — a plain HTML file

A signature's name is its file name without extension and without the
trailing " - <UUID>" Apple Mail adds, e.g.
"Oak - Mail Web - 5901A0B6-….mailsignature" → "Oak - Mail Web".

MAIL_SIGNATURE_DEFAULT names the signature used when a tool call does not ask
for one. Inline ``data:image/...;base64`` images are turned into ``cid:`` parts
so they also show in mail clients that block data URIs.
"""

from __future__ import annotations

import base64
import email
import hashlib
import os
import re
from dataclasses import dataclass, field
from email.mime.image import MIMEImage
from pathlib import Path

from . import reply_builder

_UUID_SUFFIX = re.compile(r"\s*-\s*[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}$")
_DATA_IMG = re.compile(r"""data:image/([a-zA-Z0-9.+-]+);base64,([A-Za-z0-9+/=\s]+)""")

NONE_VALUES = {"none", "no", "off", "false", "ohne", "keine"}


@dataclass
class Signature:
    name: str
    html: str                     # inner HTML, images as cid: references
    text: str                     # plain-text version
    images: dict[str, MIMEImage] = field(default_factory=dict)  # cid -> image part


def signature_name(filename: str) -> str:
    stem = Path(filename).name
    for ext in (".mailsignature", ".html", ".htm"):
        if stem.lower().endswith(ext):
            stem = stem[: -len(ext)]
            break
    return _UUID_SUFFIX.sub("", stem).strip()


def _html_from_file(path: Path) -> str:
    raw = path.read_bytes()
    if path.suffix.lower() == ".mailsignature":
        msg = email.message_from_bytes(raw)
        for part in msg.walk():
            if part.get_content_type() == "text/html":
                payload = part.get_payload(decode=True) or b""
                return payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        raise ValueError(f"{path.name}: no text/html part")
    return raw.decode("utf-8", errors="replace")


def _inline_images(markup: str) -> tuple[str, dict[str, MIMEImage]]:
    images: dict[str, MIMEImage] = {}

    def _swap(m: re.Match) -> str:
        subtype, b64 = m.group(1).lower(), re.sub(r"\s+", "", m.group(2))
        data = base64.b64decode(b64)
        cid = f"sig-{hashlib.sha256(data).hexdigest()[:16]}@signature"
        if cid not in images:
            img = MIMEImage(data, subtype)
            img.add_header("Content-ID", f"<{cid}>")
            img.add_header("Content-Disposition", "inline", filename=f"{cid.split('@')[0]}.{subtype}")
            images[cid] = img
        return f"cid:{cid}"

    return _DATA_IMG.sub(_swap, markup), images


def load_signature(path: Path) -> Signature:
    inner = reply_builder.html_inner_body(_html_from_file(path))
    html_with_cids, images = _inline_images(inner)
    return Signature(
        name=signature_name(path.name),
        html=html_with_cids,
        # A signature is a compact block: no blank lines inside it.
        text=re.sub(r"\n\s*\n", "\n", reply_builder.html_to_text(inner)),
        images=images,
    )


def available(directory: str | None = None) -> dict[str, Path]:
    """name -> file of every signature in MAIL_SIGNATURES_DIR."""
    directory = directory if directory is not None else os.environ.get("MAIL_SIGNATURES_DIR", "")
    if not directory or not os.path.isdir(directory):
        return {}
    found = {}
    for path in sorted(Path(directory).iterdir()):
        if path.is_file() and path.suffix.lower() in (".mailsignature", ".html", ".htm"):
            found[signature_name(path.name)] = path
    return found


def resolve(choice: str = "", directory: str | None = None) -> Signature | None:
    """The signature for a tool call.

    "" → MAIL_SIGNATURE_DEFAULT (none if unset); "none" → no signature;
    otherwise an exact name, or a word that matches exactly one name
    (e.g. "phone" → "Oak - Mail Web Phone"). Raises ValueError otherwise.
    """
    choice = (choice or "").strip()
    if choice.lower() in NONE_VALUES:
        return None
    sigs = available(directory)
    if not choice:
        choice = os.environ.get("MAIL_SIGNATURE_DEFAULT", "").strip()
        if not choice:
            return None
    by_lower = {name.lower(): name for name in sigs}
    if choice.lower() in by_lower:
        return load_signature(sigs[by_lower[choice.lower()]])
    matches = [name for name in sigs if choice.lower() in name.lower().split() or choice.lower() in name.lower()]
    # Prefer a whole-word match ("phone") over a substring of every name ("web").
    words = [name for name in matches if choice.lower() in name.lower().replace("-", " ").split()]
    pick = words if len(words) == 1 else matches
    if len(pick) == 1:
        return load_signature(sigs[pick[0]])
    names = ", ".join(sorted(sigs)) or "(none configured)"
    raise ValueError(f"Unknown or ambiguous signature {choice!r}. Available: {names}, or 'none'.")
