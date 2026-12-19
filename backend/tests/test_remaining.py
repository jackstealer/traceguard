"""Field-level encryption, SAML single sign-on, scheduled retention purge."""
import base64
import urllib.parse
import uuid
import zlib
from datetime import UTC, datetime, timedelta

from cryptography.fernet import Fernet
from sqlalchemy import text

from app.core.config import get_settings
from app.core.db import SessionLocal
from tests.conftest import auth
from tests.test_roadmap import CSV, _import


def test_field_encryption_and_rotation(client, admin_token, monkeypatch):
    s = get_settings()
    k1, k2 = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    monkeypatch.setattr(s, "data_encryption_keys", k1)
    h = auth(admin_token)
    body = CSV.replace(b"amount\n", b"amount,reference\n") + b"E1,A,B,2026-01-01T00:00:00Z,10,rent for flat 4B\n"
    ds = _import(client, h, "enc", body)[0]
    with SessionLocal() as db:
        raw = db.execute(text("SELECT reference, metadata FROM transactions WHERE dataset_id=:d"), {"d": ds}).one()
    assert raw[0].startswith("enc:v1:") and raw[1].startswith("enc:v1:")
    tx = client.get(f"/api/transactions?dataset_id={ds}", headers=h).json()["items"][0]
    assert tx["reference"] == "rent for flat 4B"

    # rotation: new key first, old key still decrypts, re-encrypt script moves data to the new key
    monkeypatch.setattr(s, "data_encryption_keys", f"{k2},{k1}")
    from app import encrypt_data
    encrypt_data.main()
    monkeypatch.setattr(s, "data_encryption_keys", k2)
    assert client.get(f"/api/transactions?dataset_id={ds}", headers=h).json()["items"][0]["reference"] == "rent for flat 4B"


def _cert_and_key():
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "idp.test")])
    now = datetime.now(UTC)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(1).not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=30))
            .sign(key, hashes.SHA256()))
    return (cert.public_bytes(serialization.Encoding.PEM).decode(),
            key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                              serialization.NoEncryption()).decode())


def _response(cert, key, rid, acs, audience, issuer, email, aid=None):
    from lxml import etree
    from signxml import XMLSigner
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    now = datetime.now(UTC)
    nb, na = (now - timedelta(minutes=1)).strftime(fmt), (now + timedelta(minutes=5)).strftime(fmt)
    assertion = etree.fromstring(f"""<saml:Assertion xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion" ID="{aid or '_a' + uuid.uuid4().hex}" Version="2.0" IssueInstant="{now.strftime(fmt)}">
<saml:Issuer>{issuer}</saml:Issuer>
<saml:Subject><saml:NameID>{email}</saml:NameID><saml:SubjectConfirmation Method="urn:oasis:names:tc:SAML:2.0:cm:bearer">
<saml:SubjectConfirmationData InResponseTo="{rid}" Recipient="{acs}" NotOnOrAfter="{na}"/></saml:SubjectConfirmation></saml:Subject>
<saml:Conditions NotBefore="{nb}" NotOnOrAfter="{na}"><saml:AudienceRestriction><saml:Audience>{audience}</saml:Audience></saml:AudienceRestriction></saml:Conditions>
<saml:AttributeStatement><saml:Attribute Name="email"><saml:AttributeValue>{email}</saml:AttributeValue></saml:Attribute></saml:AttributeStatement>
</saml:Assertion>""")
    signed = XMLSigner(c14n_algorithm="http://www.w3.org/2001/10/xml-exc-c14n#").sign(assertion, key=key, cert=cert)
    resp = etree.fromstring(f"""<samlp:Response xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol" ID="_r{uuid.uuid4().hex}" Version="2.0" IssueInstant="{now.strftime(fmt)}" InResponseTo="{rid}">
<samlp:Status><samlp:StatusCode Value="urn:oasis:names:tc:SAML:2.0:status:Success"/></samlp:Status></samlp:Response>""")
    resp.append(signed)
    return base64.b64encode(etree.tostring(resp)).decode()


def test_saml_single_sign_on(client, admin_token, monkeypatch):
    cert, key = _cert_and_key()
    other_cert, other_key = _cert_and_key()
    s = get_settings()
    acs, idp = "http://tg.example.test/api/auth/saml/acs", "https://idp.example.test/saml"
    for k, v in {"saml_idp_entity_id": idp, "saml_idp_sso_url": idp + "/sso", "saml_idp_cert": cert,
                 "saml_acs_url": acs, "oidc_allowed_domains": ""}.items():
        monkeypatch.setattr(s, k, v)
    assert client.get("/api/auth/saml/config").json()["enabled"] is True
    assert b"AssertionConsumerService" in client.get("/api/auth/saml/metadata").content

    login = client.get("/api/auth/saml/login", follow_redirects=False)
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(login.headers["location"]).query))
    req = zlib.decompress(base64.b64decode(q["SAMLRequest"]), -15).decode()
    rid = req.split('ID="')[1].split('"')[0]

    def post(saml):
        r = client.post("/api/auth/saml/acs", data={"SAMLResponse": saml, "RelayState": q["RelayState"]},
                        follow_redirects=False)
        return r.headers["location"]

    # wrong signer, wrong audience, wrong request id: all rejected
    assert "#sso_error=" in post(_response(other_cert, other_key, rid, acs, acs, idp, "sam@corp.test"))
    assert "#sso_error=" in post(_response(cert, key, rid, acs, "https://evil", idp, "sam@corp.test"))
    assert "#sso_error=" in post(_response(cert, key, "_other", acs, acs, idp, "sam@corp.test"))

    good = _response(cert, key, rid, acs, acs, idp, "sam@corp.test", aid="_fixed1")
    loc = post(good)
    assert "#sso=" in loc, loc
    tok = client.post("/api/auth/oidc/exchange", json={"token": loc.split("#sso=")[1]}).json()["access_token"]
    assert client.get("/api/auth/me", headers=auth(tok)).json()["email"] == "sam@corp.test"
    assert "already%20used" in post(good)  # assertion replay


def test_scheduled_retention_purge(client, admin_token):
    from app.services.datasets import scheduled_purge
    h = auth(admin_token)
    ds = _import(client, h, "old", CSV + b"P1,A,B,2026-01-01T00:00:00Z,10\n")[0]
    client.patch(f"/api/datasets/{ds}", json={"retention_days": 1}, headers=h)
    with SessionLocal() as db:
        db.execute(text("UPDATE datasets SET created_at=:t WHERE id=:d"),
                   {"t": datetime.now(UTC) - timedelta(days=3), "d": ds})
        db.commit()
    assert ds in scheduled_purge()
    assert client.get(f"/api/datasets/{ds}", headers=h).status_code == 404
