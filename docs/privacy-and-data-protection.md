# Privacy and data protection

TraceGuard processes personal data (names in narrations, account and customer identifiers, device
identifiers, transaction histories). This page lists what the software does to protect that data and
gives a record-of-processing template your organisation completes. The legal decisions in it (lawful
basis, retention period, who may receive data) belong to your organisation and its data-protection
officer, not to the software.

## What the software does

| Control | How |
|---|---|
| Access limited by need | Roles (viewer, reviewer, investigator, admin); team-scoped datasets; hidden datasets answer 404 |
| Strong sign-in | Password policy, lockout, TOTP two-factor, or company SSO (OIDC / SAML); leavers removed from the company directory are deactivated through SCIM |
| Encryption in transit | TLS at the reverse proxy (see `docs/deployment.md`) |
| Encryption at rest | Disk or managed-database encryption, plus field-level encryption of transaction narrations, source metadata, officer-entered e-filing data and MFA secrets when `DATA_ENCRYPTION_KEYS` is set |
| Storage limitation | Per-dataset retention period; expired datasets are deleted automatically every `RETENTION_PURGE_HOURS` and the deletion is audited |
| Accountability | Append-only audit log of sign-ins, data access changes, alert decisions, exports and deletions; CSV export for auditors |
| Human review | Alerts and scores are leads; closing high-priority alerts needs a second reviewer; filing drafts and e-filing files are never submitted automatically |
| Data minimisation | Import column mapping lets you skip columns you do not need; label columns are excluded from detection |

## Record of processing (template)

Fill this in and keep it with your compliance records (GDPR Art. 30; India DPDP Act 2023 and Rules).

| Item | Your answer |
|---|---|
| Controller / Data Fiduciary (legal entity, address) | |
| Data-protection officer / grievance officer (name, contact) | |
| Purpose of processing | Detection and investigation of money laundering, fraud and terrorist financing |
| Lawful basis | Usually legal obligation (e.g. PMLA 2002 and PML Rules in India; BSA in the US; AMLR / national AML law in the EU). Confirm with counsel |
| Categories of data subjects | Customers, counterparties, beneficiaries, account holders |
| Categories of personal data | Identifiers, account numbers, transaction amounts, dates, narrations, device identifiers, IP addresses if imported |
| Special-category / sensitive data | None expected; do not import health, biometric or religious data |
| Recipients | Internal compliance staff; the FIU / regulator when a report is filed; auditors |
| Transfers outside the country | State where the server and backups are hosted |
| Retention period | Set per dataset; AML record-keeping law commonly requires 5 years after the relationship ends (India: 5 years under PMLA; check yours) |
| Security measures | See the table above |
| Data-subject rights | AML law often restricts access and erasure requests while an investigation or report is pending ("tipping off" rules). Record how requests are handled |
| Privacy notice | Your customer privacy notice must mention transaction monitoring for AML/CFT purposes |
| Date of last review | |

## Key management for field encryption

1. Generate a key: `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
2. Store it in your secret manager and in an offline backup, never in the same place as database backups.
3. Set `DATA_ENCRYPTION_KEYS=<key>` and restart; then run `docker compose exec backend python -m app.encrypt_data`
   to encrypt rows imported before encryption was turned on.
4. Rotation: put a new key first (`DATA_ENCRYPTION_KEYS=<new>,<old>`), restart, run `python -m app.encrypt_data`,
   then remove the old key.

If every key is lost, the encrypted columns cannot be recovered. Identifiers used for graph analysis
(account and customer IDs, amounts, timestamps) stay unencrypted so that detection and search work;
protect them with database encryption at rest.
