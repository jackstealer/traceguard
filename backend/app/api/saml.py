"""Single sign-on with SAML 2.0 (SP-initiated, HTTP-Redirect request, HTTP-POST response).

The IdP must sign the Response or the Assertion with the configured certificate. Every value is read
only from the element the signature covers (no signature-wrapping), and the assertion is checked for
issuer, audience, recipient, validity window, InResponseTo (bound to a signed RelayState) and one-time
use. Encrypted assertions are not supported: send them signed over HTTPS. Users are resolved exactly as
for OIDC (just-in-time creation, linking on email, domain allow-list)."""
import base64
import secrets
import urllib.parse
import zlib
from datetime import UTC, datetime, timedelta

import jwt
from fastapi import APIRouter, Depends, Form, HTTPException
from fastapi.responses import RedirectResponse, Response
from lxml import etree
from sqlalchemy.orm import Session

from app.api.sso import resolve_user
from app.core.config import get_settings
from app.core.db import get_db
from app.core.ratelimit import first_use, limiter
from app.core.security import create_purpose_token, decode_purpose_token

router = APIRouter(prefix="/api/auth/saml", tags=["auth"])
NS = {"samlp": "urn:oasis:names:tc:SAML:2.0:protocol", "saml": "urn:oasis:names:tc:SAML:2.0:assertion",
      "ds": "http://www.w3.org/2000/09/xmldsig#"}
EMAIL_ATTRS = ["email", "mail", "emailaddress", "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress",
               "urn:oid:0.9.2342.19200300.100.1.3"]
SKEW = timedelta(minutes=3)


def enabled() -> bool:
    s = get_settings()
    return bool(s.saml_idp_sso_url and s.saml_idp_cert and s.saml_acs_url and s.saml_idp_entity_id)


def sp_entity_id() -> str:
    s = get_settings()
    return s.saml_sp_entity_id or s.saml_acs_url


def _app_url(path: str) -> str:
    u = urllib.parse.urlsplit(get_settings().saml_acs_url)
    return f"{u.scheme}://{u.netloc}{path}"


def _fail(message: str) -> RedirectResponse:
    return RedirectResponse(_app_url("/#sso_error=" + urllib.parse.quote(message)), status_code=303)


def _cert() -> str:
    pem = get_settings().saml_idp_cert.replace("\\n", "\n").strip()
    if "BEGIN CERTIFICATE" not in pem:
        pem = "-----BEGIN CERTIFICATE-----\n" + pem + "\n-----END CERTIFICATE-----"
    return pem


@router.get("/config")
def config() -> dict:
    return {"enabled": enabled(), "label": get_settings().saml_button_label}


@router.get("/metadata")
def metadata() -> Response:
    """Service-provider metadata to give to the identity provider."""
    if not enabled():
        raise HTTPException(404, "SAML is not configured")
    xml = (f'<?xml version="1.0"?><md:EntityDescriptor xmlns:md="urn:oasis:names:tc:SAML:2.0:metadata" '
           f'entityID="{sp_entity_id()}"><md:SPSSODescriptor AuthnRequestsSigned="false" WantAssertionsSigned="true" '
           f'protocolSupportEnumeration="urn:oasis:names:tc:SAML:2.0:protocol">'
           f'<md:NameIDFormat>urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress</md:NameIDFormat>'
           f'<md:AssertionConsumerService Binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST" '
           f'Location="{get_settings().saml_acs_url}" index="0" isDefault="true"/></md:SPSSODescriptor></md:EntityDescriptor>')
    return Response(xml, media_type="application/samlmetadata+xml")


@router.get("/login", dependencies=[Depends(limiter("saml-login", 30, 60))])
def login() -> RedirectResponse:
    if not enabled():
        raise HTTPException(404, "SAML is not configured")
    s = get_settings()
    rid = "_" + secrets.token_hex(20)
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    req = (f'<samlp:AuthnRequest xmlns:samlp="{NS["samlp"]}" xmlns:saml="{NS["saml"]}" ID="{rid}" Version="2.0" '
           f'IssueInstant="{now}" Destination="{s.saml_idp_sso_url}" AssertionConsumerServiceURL="{s.saml_acs_url}" '
           f'ProtocolBinding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST"><saml:Issuer>{sp_entity_id()}</saml:Issuer>'
           f'</samlp:AuthnRequest>')
    deflated = zlib.compress(req.encode())[2:-4]  # raw DEFLATE, as the Redirect binding requires
    params = {"SAMLRequest": base64.b64encode(deflated).decode(),
              "RelayState": create_purpose_token({"rid": rid}, "saml_relay", 10)}
    sep = "&" if "?" in s.saml_idp_sso_url else "?"
    return RedirectResponse(s.saml_idp_sso_url + sep + urllib.parse.urlencode(params), status_code=302)


def _time(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def verify_response(saml_response: str, request_id: str) -> dict:
    """Return OIDC-style claims from a verified SAML Response, or raise ValueError."""
    from signxml import XMLVerifier
    s = get_settings()
    try:
        raw = base64.b64decode(saml_response, validate=False)
        doc = etree.fromstring(raw, parser=etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False))
    except (ValueError, etree.XMLSyntaxError) as e:
        raise ValueError("Malformed SAML response") from e
    status = doc.find("samlp:Status/samlp:StatusCode", NS)
    if status is not None and not status.get("Value", "").endswith(":Success"):
        raise ValueError("The identity provider refused the sign-in")
    try:
        signed = XMLVerifier().verify(raw, x509_cert=_cert()).signed_xml
    except Exception as e:  # signxml raises several exception types
        raise ValueError("SAML signature is missing or invalid") from e
    # Use ONLY the signed element: either the Assertion itself or a Response containing it.
    assertion = signed if etree.QName(signed).localname == "Assertion" else signed.find("saml:Assertion", NS)
    if assertion is None:
        raise ValueError("No signed assertion in the SAML response")
    now = datetime.now(UTC)
    if (assertion.findtext("saml:Issuer", namespaces=NS) or "").strip() != s.saml_idp_entity_id:
        raise ValueError("Unexpected SAML issuer")
    cond = assertion.find("saml:Conditions", NS)
    if cond is None:
        raise ValueError("SAML assertion has no conditions")
    nb, noa = _time(cond.get("NotBefore")), _time(cond.get("NotOnOrAfter"))
    if (nb and now + SKEW < nb) or not noa or now - SKEW >= noa:
        raise ValueError("SAML assertion is outside its validity window")
    audiences = [a.text.strip() for a in cond.findall("saml:AudienceRestriction/saml:Audience", NS) if a.text]
    if sp_entity_id() not in audiences:
        raise ValueError("SAML assertion is for another audience")
    scd = assertion.find("saml:Subject/saml:SubjectConfirmation/saml:SubjectConfirmationData", NS)
    if scd is None or scd.get("Recipient") != s.saml_acs_url or scd.get("InResponseTo") != request_id:
        raise ValueError("SAML assertion does not answer this sign-in request")
    scd_noa = _time(scd.get("NotOnOrAfter"))
    if not scd_noa or now - SKEW >= scd_noa:
        raise ValueError("SAML assertion has expired")
    if not first_use("saml:" + (assertion.get("ID") or "")):
        raise ValueError("SAML assertion was already used")
    name_id = (assertion.findtext("saml:Subject/saml:NameID", namespaces=NS) or "").strip()
    if not name_id:
        raise ValueError("SAML assertion has no NameID")
    attrs: dict[str, str] = {}
    for a in assertion.findall("saml:AttributeStatement/saml:Attribute", NS):
        v = a.findtext("saml:AttributeValue", namespaces=NS)
        if v:
            attrs[a.get("Name", "").lower()] = v.strip()
    wanted = [s.saml_email_attribute.lower()] + EMAIL_ATTRS
    email = next((attrs[k] for k in wanted if k in attrs), None) or (name_id if "@" in name_id else None)
    return {"iss": s.saml_idp_entity_id, "sub": name_id, "email": email, "email_verified": True,
            "preferred_username": attrs.get("uid") or attrs.get("username") or (email or name_id)}


@router.post("/acs")
def acs(SAMLResponse: str = Form(...), RelayState: str = Form(""), db: Session = Depends(get_db)) -> RedirectResponse:
    if not enabled():
        raise HTTPException(404, "SAML is not configured")
    try:
        rid = decode_purpose_token(RelayState, "saml_relay")["rid"]
    except (jwt.PyJWTError, KeyError):
        return _fail("Sign-in session expired; please try again")
    try:
        claims = verify_response(SAMLResponse, rid)
        user = resolve_user(db, claims)
    except ValueError as e:
        return _fail(str(e))
    except PermissionError as e:
        return _fail(str(e))
    return RedirectResponse(_app_url("/#sso=" + create_purpose_token({"sub": str(user.id), "jti": secrets.token_hex(16)}, "sso", 2)),
                            status_code=303)
