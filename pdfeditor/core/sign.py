"""Signatures - the two very different things Acrobat calls "sign".

1. Fill & Sign  : a picture of a signature stamped on the page (no cryptography).
2. Digital ID   : a CMS/PKCS#7 signature over the file's /ByteRange, made with a
                  private key + X.509 certificate stored in a PKCS#12 (.pfx/.p12).

Digital signing is done with pyHanko (PAdES / ETSI.CAdES.detached). The signature is
appended as an *incremental update*, and later edits in this app are appended too,
so the signed bytes never change and a validator can tell what happened after signing.
"""
from __future__ import annotations

import io
import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pymupdf
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from .edit import add_image
from .geometry import display_to_pdf_user

from ..workspace import DATA_DIR

IDS_DIR = DATA_DIR / "ids"  # Digital IDs (.p12 + public .cer) live next to the sessions
IDS_DIR.mkdir(parents=True, exist_ok=True)


# ----------------------------------------------------------------------------- Fill & Sign
def stamp_signature_image(doc: pymupdf.Document, pno: int, rect, image_data: str) -> None:
    """Visual signature only: an image placed into the page content."""
    add_image(doc, pno, rect, image_data, keep_proportion=True)


# ----------------------------------------------------------------------------- Digital IDs
def _id_meta_from_cert(cert: x509.Certificate, kind: str) -> dict:
    def attr(oid):
        vals = cert.subject.get_attributes_for_oid(oid)
        return vals[0].value if vals else ""

    return {
        "name": attr(NameOID.COMMON_NAME),
        "email": attr(NameOID.EMAIL_ADDRESS),
        "organization": attr(NameOID.ORGANIZATION_NAME),
        "issuer": cert.issuer.rfc4514_string(),
        "serial": format(cert.serial_number, "x"),
        "not_before": cert.not_valid_before_utc.isoformat(),
        "not_after": cert.not_valid_after_utc.isoformat(),
        "fingerprint_sha256": cert.fingerprint(hashes.SHA256()).hex(":"),
        "self_signed": cert.issuer == cert.subject,
        "kind": kind,
    }


def _store_id(p12: bytes, cert: x509.Certificate, kind: str) -> dict:
    id_ = uuid.uuid4().hex[:10]
    (IDS_DIR / f"{id_}.p12").write_bytes(p12)
    (IDS_DIR / f"{id_}.cer").write_bytes(cert.public_bytes(serialization.Encoding.DER))
    meta = {"id": id_, "created": datetime.now(timezone.utc).isoformat(), **_id_meta_from_cert(cert, kind)}
    (IDS_DIR / f"{id_}.json").write_text(json.dumps(meta, indent=2), "utf-8")
    return meta


def create_digital_id(name: str, password: str, *, email: str = "", organization: str = "",
                      org_unit: str = "", country: str = "", years: int = 5) -> dict:
    """Self-signed Digital ID, like Acrobat's "Create a new Digital ID":
    RSA-2048 key + X.509 certificate, saved as a password-protected PKCS#12 file."""
    if not name.strip():
        raise ValueError("Name is required.")
    if len(password) < 6:
        raise ValueError("Use a password of at least 6 characters to protect the Digital ID.")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    attrs = [x509.NameAttribute(NameOID.COMMON_NAME, name.strip())]
    if organization:
        attrs.append(x509.NameAttribute(NameOID.ORGANIZATION_NAME, organization))
    if org_unit:
        attrs.append(x509.NameAttribute(NameOID.ORGANIZATIONAL_UNIT_NAME, org_unit))
    if country and len(country) == 2:
        attrs.append(x509.NameAttribute(NameOID.COUNTRY_NAME, country.upper()))
    if email:
        attrs.append(x509.NameAttribute(NameOID.EMAIL_ADDRESS, email))
    subject = x509.Name(attrs)
    now = datetime.now(timezone.utc)
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject).issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=365 * max(1, min(years, 20))))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=True, key_encipherment=False,
                                     data_encipherment=True, key_agreement=False, key_cert_sign=False,
                                     crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.EMAIL_PROTECTION,
                                              x509.ObjectIdentifier("1.2.840.113583.1.1.5")]),  # PDF signing EKU
                       critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
    )
    if email:
        builder = builder.add_extension(x509.SubjectAlternativeName([x509.RFC822Name(email)]), critical=False)
    cert = builder.sign(key, hashes.SHA256())
    p12 = pkcs12.serialize_key_and_certificates(
        name=name.encode(), key=key, cert=cert, cas=None,
        encryption_algorithm=serialization.BestAvailableEncryption(password.encode()))
    return _store_id(p12, cert, "self-signed")


def import_digital_id(p12_bytes: bytes, password: str) -> dict:
    try:
        key, cert, _cas = pkcs12.load_key_and_certificates(p12_bytes, password.encode() if password else None)
    except Exception as e:
        raise ValueError(f"Could not open the Digital ID file (wrong password or not a PKCS#12 file): {e}")
    if key is None or cert is None:
        raise ValueError("The file does not contain both a private key and a certificate.")
    return _store_id(p12_bytes, cert, "imported")


def list_digital_ids() -> list[dict]:
    out = []
    for f in sorted(IDS_DIR.glob("*.json")):
        try:
            out.append(json.loads(f.read_text("utf-8")))
        except Exception:
            pass
    return out


def delete_digital_id(id_: str) -> None:
    if not id_.isalnum():
        raise ValueError("bad id")
    for ext in (".p12", ".cer", ".json"):
        (IDS_DIR / f"{id_}{ext}").unlink(missing_ok=True)


def export_certificate(id_: str) -> bytes:
    """Public certificate (.cer) - what you send to others so they can trust your signatures."""
    p = IDS_DIR / f"{id_}.cer"
    if not id_.isalnum() or not p.exists():
        raise ValueError("Unknown Digital ID")
    return p.read_bytes()


# ----------------------------------------------------------------------------- signing
def _unique_field_name(doc: pymupdf.Document) -> str:
    existing = {w.field_name for p in doc for w in p.widgets()}
    n = 1
    while f"Signature{n}" in existing:
        n += 1
    return f"Signature{n}"


def digitally_sign(src: Path, dst: Path, *, id_: str, password: str, page: int | None = None, rect=None,
                   reason: str = "", location: str = "", contact: str = "", certify: bool = False,
                   tsa_url: str = "", appearance_image: str | None = None) -> dict:
    from pyhanko import stamp
    from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
    from pyhanko.sign import fields, signers
    from pyhanko.sign.timestamps import HTTPTimeStamper

    p12 = IDS_DIR / f"{id_}.p12"
    if not id_.isalnum() or not p12.exists():
        raise ValueError("Unknown Digital ID.")
    try:  # validate password with a clear error first
        pkcs12.load_key_and_certificates(p12.read_bytes(), password.encode())
    except Exception:
        raise ValueError("Wrong Digital ID password.")
    signer = signers.SimpleSigner.load_pkcs12(pfx_file=str(p12), passphrase=password.encode())
    if signer is None:
        raise ValueError("Could not load the Digital ID.")

    with pymupdf.open(src) as doc:
        field_name = _unique_field_name(doc)
        box = None
        if rect is not None and page is not None:
            box = tuple(round(v) for v in display_to_pdf_user(doc[page], rect))

    lines = ["Digitally signed by %(signer)s", "Date: %(ts)s"]
    if reason:
        lines.append("Reason: " + reason.replace("%", "%%"))
    if location:
        lines.append("Location: " + location.replace("%", "%%"))
    style_kwargs = {"stamp_text": "\n".join(lines), "border_width": 1}
    if appearance_image:
        from PIL import Image
        from pyhanko.pdf_utils.images import PdfImage

        from .edit import decode_data_url
        style_kwargs["background"] = PdfImage(Image.open(io.BytesIO(decode_data_url(appearance_image))))
        style_kwargs["background_opacity"] = 0.6
    style = stamp.TextStampStyle(**style_kwargs)

    meta = signers.PdfSignatureMetadata(
        field_name=field_name, reason=reason or None, location=location or None,
        contact_info=contact or None, md_algorithm="sha256",
        subfilter=fields.SigSeedSubFilter.PADES, certify=certify,
        signer_key_usage={"digital_signature"},
    )
    timestamper = HTTPTimeStamper(tsa_url) if tsa_url else None
    new_field = fields.SigFieldSpec(field_name, on_page=page or 0, box=box) if box else None
    with open(src, "rb") as inf:
        writer = IncrementalPdfFileWriter(inf, strict=False)
        pdf_signer = signers.PdfSigner(meta, signer=signer, stamp_style=style, timestamper=timestamper,
                                       new_field_spec=new_field)
        with open(dst, "wb") as out:
            pdf_signer.sign_pdf(writer, output=out)
    return {"field": field_name, "visible": box is not None}


# ----------------------------------------------------------------------------- validation
def _trusted_roots():
    from asn1crypto import x509 as ax509
    roots = []
    for cer in IDS_DIR.glob("*.cer"):
        try:
            roots.append(ax509.Certificate.load(cer.read_bytes()))
        except Exception:
            pass
    return roots


def verify_signatures(path: Path) -> list[dict]:
    """Validate every signature: integrity (ByteRange hash), cryptographic validity,
    trust (chain to a trusted root - here: your own Digital IDs), coverage and
    changes made after signing."""
    from pyhanko.pdf_utils.reader import PdfFileReader
    from pyhanko.sign.validation import validate_pdf_signature
    from pyhanko.sign.validation.settings import KeyUsageConstraints
    from pyhanko_certvalidator import ValidationContext

    results = []
    with open(path, "rb") as f:
        reader = PdfFileReader(f, strict=False)
        sigs = reader.embedded_signatures
        for sig in sigs:
            item: dict = {"field": sig.field_name}
            try:
                vc = ValidationContext(trust_roots=_trusted_roots(), allow_fetching=False,
                                       revocation_mode="soft-fail")
                st = validate_pdf_signature(
                    sig, vc, key_usage_settings=KeyUsageConstraints(
                        key_usage={"digital_signature", "non_repudiation"}, match_all_key_usages=False))
                cert = st.signing_cert
                sd = sig.sig_object
                mod = getattr(st, "modification_level", None)
                cov = getattr(st, "coverage", None)
                item.update({
                    "signer": cert.subject.human_friendly if cert else "",
                    "signer_cn": (cert.subject.native.get("common_name") if cert else "") or "",
                    "issuer": cert.issuer.human_friendly if cert else "",
                    "self_signed": bool(cert and cert.self_signed),
                    "signing_time": st.signer_reported_dt.isoformat() if st.signer_reported_dt else None,
                    "reason": str(sd.get("/Reason", "")) if sd.get("/Reason") is not None else "",
                    "location": str(sd.get("/Location", "")) if sd.get("/Location") is not None else "",
                    "intact": bool(st.intact),
                    "valid": bool(st.valid),
                    "trusted": bool(st.trusted),
                    "coverage": cov.name if cov is not None else "",
                    "modified_after_signing": (mod.name if mod is not None else "UNKNOWN"),
                    "docmdp_ok": getattr(st, "docmdp_ok", None),
                    "subfilter": str(sd.get("/SubFilter", "")),
                    "digest": st.md_algorithm,
                    "timestamped": st.timestamp_validity is not None,
                    "summary": _summary(st),
                })
            except Exception as e:  # report, don't crash the panel
                item.update({"error": str(e), "intact": False, "valid": False, "trusted": False,
                             "summary": "Could not validate this signature."})
            results.append(item)
    return results


def _summary(st) -> str:
    if not st.intact or not st.valid:
        return "INVALID - the document was altered after signing or the signature is corrupt."
    cov = getattr(st, "coverage", None)
    mod = getattr(st, "modification_level", None)
    changed = ""
    if cov is not None and cov.name != "ENTIRE_FILE":
        changed = (" The document has been changed since it was signed"
                   + (f" ({mod.name.replace('_', ' ').lower()})." if mod is not None else "."))
    if st.trusted:
        return "Valid - signed and the signer's identity is trusted." + changed
    return ("Signature is cryptographically valid, but the signer's identity is not trusted on this machine "
            "(e.g. a self-signed ID from someone else)." + changed)


def sanitize_filename(name: str) -> str:
    return re.sub(r"[^\w.\- ]+", "_", name).strip() or "document"
