"""Regulator submission files (FinCEN SAR XML, FIU-IND FINGate pack) and SCIM 2.0 provisioning."""
import csv
import io
import json
import zipfile

from lxml import etree

from app.services import efiling
from tests.conftest import auth
from tests.test_hardening import _synthetic

SAR = {
    "transmitter.name": "Acme Bank NA", "transmitter.tin": "234567891", "transmitter.tcc": "PBSA1234",
    "transmitter.street": "1 Main St", "transmitter.city": "Austin", "transmitter.state": "TX", "transmitter.zip": "78701",
    "transmitter.country": "US", "transmitter.phone": "512-555-0100", "transmitter.contact_name": "Jane Officer",
    "filer.name": "Acme Bank NA", "filer.ein": "234567891", "filer.regulator": "4", "filer.org_type": "2",
    "filer.street": "1 Main St", "filer.city": "Austin", "filer.state": "TX", "filer.zip": "78701", "filer.country": "US",
    "filer.contact_office": "BSA Office", "filer.contact_phone": "5125550101", "activity.total_usd": "125000",
    "subject.0.name": "Doe", "subject.0.first_name": "John", "subject.0.dob": "1980-02-03", "subject.0.tin": "456123789",
}
STR = {
    "report.source_of_funds": "Cash deposits from unrelated third parties", "report.destination_of_funds": "Crypto exchange",
    "subject.0.name": "Ravi", "subject.0.last_name": "Kumar", "subject.0.gender": "Male", "subject.0.dob": "1985-04-01",
    "subject.0.pan": "ABCDE1234F", "subject.0.ucic": "U1", "subject.0.customer_id": "C1", "subject.0.address1": "12 MG Road",
    "subject.0.locality": "Indiranagar", "subject.0.city": "Bengaluru", "subject.0.district": "Bengaluru Urban",
    "subject.0.state": "Karnataka", "subject.0.pin": "560038", "subject.0.opening_date": "2020-01-01",
    "subject.0.branch_code": "BLR001",
}


def _investigation(client, h):
    ds = _synthetic(client, h["Authorization"].split()[1])
    client.post("/api/detection/run", headers=h, json={"dataset_id": ds})
    alert = client.get(f"/api/alerts?dataset_id={ds}", headers=h).json()["items"][0]
    inv = client.post("/api/investigations", headers=h, json={"title": "Mule ring", "alert_ids": [alert["id"]]}).json()
    client.patch(f"/api/investigations/{inv['id']}", headers=h,
                 json={"conclusion": "warrants_escalation", "conclusion_reasoning": "Funds layered within hours."})
    return inv["id"]


def _complete(client, h, inv, regime, values):
    form = client.get(f"/api/investigations/{inv}/filing?regime={regime}", headers=h).json()
    subjects = sorted({f["key"].split(".")[1] for f in form["fields"] if f["key"].startswith("subject.")}, key=int)
    full = {}
    for i in subjects:  # same identity data for every flagged account; enough for the format checks
        full.update({k.replace("subject.0.", f"subject.{i}."): v for k, v in values.items() if k.startswith("subject.0.")})
    full.update({k: v for k, v in values.items() if not k.startswith("subject.")})
    r = client.put(f"/api/investigations/{inv}/filing", headers=h, json={"regime": regime, "values": full})
    assert r.status_code == 200, r.text
    return r.json(), len(subjects)


def test_fincen_sar_xml_is_schema_valid(client, admin_token):
    h = auth(admin_token)
    inv = _investigation(client, h)
    empty = client.post("/api/reports/generate", headers=h, json={"investigation_id": inv, "format": "sar_xml"})
    assert empty.status_code == 422 and any("TIN" in p for p in empty.json()["error"]["details"])
    form, n = _complete(client, h, inv, "fincen_sar", SAR)
    assert form["problems"] == [], form["problems"]
    rep = client.post("/api/reports/generate", headers=h, json={"investigation_id": inv, "format": "sar_xml"})
    assert rep.status_code == 201, rep.text
    res = client.get(f"/api/reports/{rep.json()['id']}", headers=h)
    assert res.headers["content-type"].startswith("application/xml")
    doc = etree.fromstring(res.content)
    assert efiling._schema().validate(etree.ElementTree(doc))  # FinCEN's published batch schema
    ns = {"fc2": efiling.FC2}
    assert doc.get("ActivityCount") == "1" and doc.get("TotalAmount") == "125000" and doc.get("PartyCount") == str(n)
    assert doc.findtext("fc2:FormTypeCode", namespaces=ns) == "SARX"
    codes = [p.text for p in doc.iterfind(".//fc2:Activity/fc2:Party/fc2:ActivityPartyTypeCode", ns)]
    assert codes[:5] == ["35", "37", "30", "8", "34"] and codes.count("33") == n
    seqs = [e.get("SeqNum") for e in doc.iter() if e.get("SeqNum")]
    assert len(seqs) == len(set(seqs))
    assert "Funds layered within hours." in "".join(t.text for t in doc.iterfind(".//fc2:ActivityNarrativeText", ns))


def test_fincen_sar_long_narrative_and_amendment(client, admin_token):
    h = auth(admin_token)
    inv = _investigation(client, h)
    _complete(client, h, inv, "fincen_sar", {**SAR, "narrative": "x" * 9000, "filing.type": "correct",
                                              "filing.prior_bsa_id": "31000000000001", "activity.codes": "8999",
                                              "activity.other_text": "Layering"})
    rep = client.post("/api/reports/generate", headers=h, json={"investigation_id": inv, "format": "sar_xml"})
    assert rep.status_code == 201, rep.text
    doc = etree.fromstring(client.get(f"/api/reports/{rep.json()['id']}", headers=h).content)
    ns = {"fc2": efiling.FC2}
    assert len(doc.findall(".//fc2:ActivityNarrativeInformation", ns)) == 3
    assert doc.findtext(".//fc2:CorrectsAmendsPriorReportIndicator", namespaces=ns) == "Y"
    assert doc.findtext(".//fc2:SuspiciousActivityTypeID", namespaces=ns) == "8"


def test_fiu_ind_fingate_pack(client, admin_token):
    h = auth(admin_token)
    inv = _investigation(client, h)
    bad, _ = _complete(client, h, inv, "fiu_ind_str", {**STR, "subject.0.pan": "BAD", "subject.0.pin": "12"})
    assert any("PAN" in p for p in bad["problems"]) and any("PIN" in p for p in bad["problems"])
    form, n = _complete(client, h, inv, "fiu_ind_str", STR)
    assert form["problems"] == [], form["problems"]
    rep = client.post("/api/reports/generate", headers=h, json={"investigation_id": inv, "format": "str_pack"})
    assert rep.status_code == 201, rep.text
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/reports/{rep.json()['id']}", headers=h).content))
    assert set(z.namelist()) == {"manifest.json", "KC1.csv", "KC2.csv", "GT1.csv", "GS1.json"}
    kc1 = list(csv.DictReader(io.StringIO(z.read("KC1.csv").decode("utf-8-sig"))))
    assert len(kc1) == n and kc1[0]["PAN"] == "ABCDE1234F" and kc1[0]["Primary Address Pin Code"] == "560038"
    gt1 = list(csv.DictReader(io.StringIO(z.read("GT1.csv").decode("utf-8-sig"))))
    assert gt1 and list(gt1[0]) == efiling.GT1_COLUMNS and all(r["Amount (INR)"] for r in gt1)
    gs1 = json.loads(z.read("GS1.json"))
    assert gs1["persons"][0]["role"] == "Main" and "Funds layered within hours." in gs1["narration"]
    # stored encrypted-capable, never returned to another dataset's user: covered by access.check in the route


def _scim_key(client, h, scopes=("scim",)):
    r = client.post("/api/api-keys", headers=h, json={"name": "directory", "scopes": list(scopes)})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['key']}", "Content-Type": "application/scim+json"}


def test_scim_user_lifecycle(client, admin_token):
    h = auth(admin_token)
    s = _scim_key(client, h)
    assert client.get("/api/scim/v2/Users", headers=_scim_key(client, h, ("score",))).status_code == 401
    assert client.get("/api/scim/v2/Users").json()["schemas"] == ["urn:ietf:params:scim:api:messages:2.0:Error"]
    assert client.get("/api/scim/v2/ServiceProviderConfig", headers=s).json()["patch"]["supported"] is True
    assert client.get("/api/scim/v2/Users?filter=userName%20eq%20%22jane%40corp.com%22", headers=s).json()["totalResults"] == 0
    body = {"schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"], "userName": "jane@corp.com", "externalId": "00u1",
            "active": True, "emails": [{"value": "jane@corp.com", "primary": True}], "name": {"givenName": "Jane"},
            "roles": [{"value": "investigator"}]}
    r = client.post("/api/scim/v2/Users", headers=s, content=json.dumps(body))
    assert r.status_code == 201 and r.headers["content-type"].startswith("application/scim+json"), r.text
    uid = r.json()["id"]
    assert "roles" not in r.json() and r.json()["externalId"] == "00u1"  # roles not echoed (Okta stores them as strings)
    assert next(u for u in client.get("/api/users", headers=h).json() if u["username"] == "jane@corp.com")["role"] == "investigator"
    assert client.post("/api/scim/v2/Users", headers=s, content=json.dumps(body)).json()["scimType"] == "uniqueness"
    admin_role = client.post("/api/scim/v2/Users", headers=s, content=json.dumps({**body, "userName": "x@corp.com",
                                                                                    "externalId": "00u2", "roles": [{"value": "admin"}]}))
    assert admin_role.status_code == 400  # admin is never granted through the directory
    found = client.get('/api/scim/v2/Users?filter=externalId eq "00u1"', headers=s).json()
    assert found["totalResults"] == 1 and found["Resources"][0]["id"] == uid
    # Entra-style deactivation: string boolean, no path
    p = client.patch(f"/api/scim/v2/Users/{uid}", headers=s, content=json.dumps(
        {"schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
         "Operations": [{"op": "Replace", "path": "active", "value": "False"}]}))
    assert p.status_code == 200 and p.json()["active"] is False, p.text
    users = {u["username"]: u for u in client.get("/api/users", headers=h).json()}
    assert users["jane@corp.com"]["is_active"] is False
    p = client.patch(f"/api/scim/v2/Users/{uid}", headers=s, content=json.dumps(
        {"Operations": [{"op": "replace", "value": {"active": True, "emails": [{"value": "j@corp.com", "primary": True}]}}]}))
    assert p.json()["active"] is True and p.json()["emails"][0]["value"] == "j@corp.com"
    assert client.delete(f"/api/scim/v2/Users/{uid}", headers=s).status_code == 204
    assert client.get(f"/api/scim/v2/Users/{uid}", headers=s).status_code == 404  # gone for SCIM, kept for audit
    assert users["jane@corp.com"]["id"] == int(uid)
    assert client.get('/api/scim/v2/Users?filter=userName eq "jane@corp.com"', headers=s).json()["totalResults"] == 0
    back = client.post("/api/scim/v2/Users", headers=s, content=json.dumps(body))  # re-created: same account restored
    assert back.status_code == 201 and back.json()["id"] == uid and back.json()["active"] is True
    assert client.get("/api/scim/v2/Users/99999", headers=s).status_code == 404
    # the only admin cannot be switched off from the directory
    me = client.get("/api/auth/me", headers=h).json()["id"]
    last = client.patch(f"/api/scim/v2/Users/{me}", headers=s,
                        content=json.dumps({"Operations": [{"op": "replace", "path": "active", "value": False}]}))
    assert last.status_code == 400 and last.json()["scimType"] == "mutability"


def test_scim_groups_map_to_teams(client, admin_token):
    h = auth(admin_token)
    s = _scim_key(client, h)
    ids = [client.post("/api/scim/v2/Users", headers=s, content=json.dumps({"userName": n})).json()["id"] for n in ("ann", "bob")]
    g = client.post("/api/scim/v2/Groups", headers=s, content=json.dumps(
        {"displayName": "AML Mumbai", "externalId": "g1", "members": [{"value": ids[0]}]}))
    assert g.status_code == 201, g.text
    gid = g.json()["id"]
    p = client.patch(f"/api/scim/v2/Groups/{gid}", headers=s, content=json.dumps({"Operations": [
        {"op": "add", "path": "members", "value": [{"value": ids[1]}]},
        {"op": "remove", "path": f'members[value eq "{ids[0]}"]'},
        {"op": "replace", "path": "displayName", "value": "AML India"}]}))
    assert p.status_code == 200, p.text
    assert [m["value"] for m in p.json()["members"]] == [ids[1]] and p.json()["displayName"] == "AML India"
    team = next(t for t in client.get("/api/teams", headers=h).json() if t["id"] == int(gid))
    assert team["name"] == "AML India"
    assert client.get(f"/api/scim/v2/Users/{ids[1]}", headers=s).json()["groups"][0]["display"] == "AML India"
    assert client.get('/api/scim/v2/Groups?filter=displayName eq "AML India"', headers=s).json()["totalResults"] == 1
    bad = client.patch(f"/api/scim/v2/Groups/{gid}", headers=s, content=json.dumps(
        {"Operations": [{"op": "add", "path": "members", "value": [{"value": "424242"}]}]}))
    assert bad.status_code == 400
    ds = client.post("/api/datasets", headers=h, json={"name": "team data", "team_id": int(gid)}).json()["id"]
    assert client.delete(f"/api/scim/v2/Groups/{gid}", headers=s).status_code == 409
    client.delete(f"/api/datasets/{ds}", headers=h)
    page = client.get("/api/scim/v2/Users?startIndex=2&count=1", headers=s).json()
    assert page["startIndex"] == 2 and page["itemsPerPage"] == 1 and page["totalResults"] >= 3


def test_fincen_business_rules_and_acknowledgement(client, admin_token):
    h = auth(admin_token)
    inv = _investigation(client, h)
    form, _ = _complete(client, h, inv, "fincen_sar", {**SAR, "transmitter.tcc": "XBSA1234", "filer.ein": "123456789",
                                                        "filer.zip": "787010000", "activity.to": "2000-01-01"})
    joined = " | ".join(form["problems"])
    for code in ("G16", "C21", "C16", "B25"):
        assert f"FinCEN {code}" in joined, joined
    form, _ = _complete(client, h, inv, "fincen_sar", {**SAR, "transmitter.tcc": "TBSATEST"})  # FinCEN User Test TCC
    assert form["problems"] == [], form["problems"]
    rep = client.post("/api/reports/generate", headers=h, json={"investigation_id": inv, "format": "sar_xml"}).json()
    ack = b"""<?xml version="1.0" encoding="UTF-8"?>
<EFilingBatchXML xmlns="www.fincen.gov/base" SeqNum="1" StatusCode="A">
 <EFilingSubmissionXML SeqNum="1" StatusCode="A">
  <EFilingActivityXML SeqNum="1">
   <BSAID>31000055053784</BSAID>
   <EFilingActivityErrorXML SeqNum="1">
    <ErrorContextText>EFilingBatchXML/Activity[1]/Party[25]/PartyIdentification[49]/PartyIdentificationNumberText</ErrorContextText>
    <ErrorElementNameText>PartyIdentificationNumberText</ErrorElementNameText>
    <ErrorLevelText>WARN</ErrorLevelText>
    <ErrorText>The value recorded for the EIN or SSN/ITIN is an invalid number string.</ErrorText>
    <ErrorTypeCode>C21</ErrorTypeCode>
   </EFilingActivityErrorXML>
  </EFilingActivityXML>
 </EFilingSubmissionXML>
</EFilingBatchXML>"""
    r = client.post(f"/api/reports/{rep['id']}/acknowledgement", headers=h, files={"file": ("ack.xml", ack, "text/xml")})
    assert r.status_code == 200, r.text
    a = r.json()["acknowledgement"]
    assert a["bsa_id"] == "31000055053784" and a["accepted"] is True and a["activities"][0]["errors"][0]["code"] == "C21"
    listed = client.get(f"/api/reports?investigation_id={inv}", headers=h).json()
    assert any((x["acknowledgement"] or {}).get("bsa_id") == "31000055053784" for x in listed)
    evil = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><EFilingBatchXML>&e;</EFilingBatchXML>'
    assert client.post(f"/api/reports/{rep['id']}/acknowledgement", headers=h,
                       files={"file": ("a.xml", evil, "text/xml")}).status_code == 422


def test_fingate_pack_follows_official_template(client, admin_token, tmp_path, monkeypatch):
    from app.core.config import get_settings
    (tmp_path / "KC1.csv").write_text("UCIC,First name,Last Name,PAN Number,Primary Address Pin Code,Religion\n", encoding="utf-8")
    monkeypatch.setattr(get_settings(), "fingate_template_dir", str(tmp_path))
    h = auth(admin_token)
    inv = _investigation(client, h)
    _complete(client, h, inv, "fiu_ind_str", STR)
    rep = client.post("/api/reports/generate", headers=h, json={"investigation_id": inv, "format": "str_pack"})
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/reports/{rep.json()['id']}", headers=h).content))
    rows = list(csv.DictReader(io.StringIO(z.read("KC1.csv").decode("utf-8-sig"))))
    assert list(rows[0]) == ["UCIC", "First name", "Last Name", "PAN Number", "Primary Address Pin Code", "Religion"]
    assert rows[0]["First name"] == "Ravi" and rows[0]["Primary Address Pin Code"] == "560038" and rows[0]["Religion"] == ""
    fit = json.loads(z.read("manifest.json"))["column_mapping"]["KC1"]
    assert set(fit["template_columns_left_blank"]) == {"PAN Number", "Religion"} and "PAN" in fit["traceguard_columns_not_in_template"]
    assert fit["template"] == "official FINGate template"


def test_scim_etag_bulk_and_excluded_attributes(client, admin_token):
    h = auth(admin_token)
    s = _scim_key(client, h)
    cfg = client.get("/api/scim/v2/ServiceProviderConfig", headers=s).json()
    assert cfg["etag"]["supported"] and cfg["bulk"]["supported"]
    res = client.post("/api/scim/v2/Bulk", headers=s, content=json.dumps({
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:BulkRequest"], "failOnErrors": 5, "Operations": [
            {"method": "POST", "path": "/Users", "bulkId": "u1", "data": {"userName": "carol"}},
            {"method": "POST", "path": "/Groups", "bulkId": "g1",
             "data": {"displayName": "Bulk team", "members": [{"value": "bulkId:u1"}]}},
            {"method": "PATCH", "path": "/Users/bulkId:u1",
             "data": {"Operations": [{"op": "replace", "path": "active", "value": False}]}},
            {"method": "DELETE", "path": "/Users/99999"}]}))
    assert res.status_code == 200, res.text
    ops = res.json()["Operations"]
    assert [o["status"] for o in ops] == ["201", "201", "200", "404"]
    gid = ops[1]["location"].rsplit("/", 1)[1]
    g = client.get(f"/api/scim/v2/Groups/{gid}", headers=s)
    assert g.json()["members"][0]["display"] == "carol"
    etag = g.headers["etag"]
    assert etag.startswith('W/"') and client.get(f"/api/scim/v2/Groups/{gid}", headers={**s, "If-None-Match": etag}).status_code == 304
    assert "members" not in client.get(f"/api/scim/v2/Groups/{gid}?excludedAttributes=members", headers=s).json()
    stale = client.patch(f"/api/scim/v2/Groups/{gid}", headers={**s, "If-Match": 'W/"old"'},
                         content=json.dumps({"Operations": [{"op": "replace", "path": "displayName", "value": "x"}]}))
    assert stale.status_code == 412
    ok = client.patch(f"/api/scim/v2/Groups/{gid}", headers={**s, "If-Match": etag},
                      content=json.dumps({"Operations": [{"op": "replace", "path": "displayName", "value": "Renamed"}]}))
    assert ok.status_code == 200 and ok.headers["etag"] != etag
