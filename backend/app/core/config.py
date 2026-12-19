from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All runtime configuration comes from environment variables (or a local .env)."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "TraceGuard"
    environment: str = "development"
    log_level: str = "INFO"

    database_url: str = "postgresql+psycopg://traceguard:traceguard@localhost:5432/traceguard"

    # No default: a missing secret must fail loudly rather than fall back to a known value.
    jwt_secret: str = Field(min_length=32)
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 60 * 8

    cors_origins: list[str] = ["http://localhost:5173"]
    max_upload_mb: int = 100
    data_dir: str = "./data"

    # Optional copilot LLM integration (Phase 11). Empty means retrieval-only mode.
    llm_api_key: str = ""
    llm_model: str = ""
    # Sending transaction facts to an external LLM is a data transfer: it must be switched on explicitly.
    llm_allow_data_egress: bool = False

    # Account protection
    login_max_failures: int = 5
    lockout_minutes: int = 15
    signup_enabled: bool = True  # anyone can request an account; an admin approves each one

    # Alert disposition SLA in days, by priority
    sla_days_high: int = 7
    sla_days_medium: int = 14
    sla_days_low: int = 30

    # Optional: POST a JSON notice here for new high-priority alerts, assignments and watchlist hits.
    notify_webhook_url: str = ""

    # Bearer token for GET /api/metrics (Prometheus). Empty disables the endpoint.
    metrics_token: str = ""
    # Four-eyes: closing an alert of these priorities needs a second person's approval ("" turns it off).
    four_eyes_priorities: str = "high"
    # Pre-filled into regulatory filing drafts (FIU-IND STR / FinCEN SAR); blank fields are flagged to complete.
    reporting_entity_name: str = ""
    reporting_entity_id: str = ""  # FIU-IND FIU-REID or the institution's TIN/EIN
    reporting_entity_country: str = ""
    principal_officer_name: str = ""
    principal_officer_email: str = ""
    principal_officer_phone: str = ""
    # Single sign-on (OpenID Connect, e.g. Azure AD / Entra ID, Okta, Google Workspace, Keycloak).
    oidc_issuer: str = ""          # e.g. https://login.microsoftonline.com/<tenant>/v2.0 ; empty = SSO off
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_redirect_uri: str = ""    # https://<your host>/api/auth/oidc/callback
    oidc_scopes: str = "openid email profile"
    oidc_default_role: str = "viewer"  # role for users created on first SSO sign-in
    oidc_auto_create: bool = True
    oidc_allowed_domains: str = ""  # comma list of email domains allowed to sign in; empty = any
    oidc_button_label: str = "Sign in with SSO"
    # Field-level encryption of personal data (comma list of Fernet keys; first one encrypts). Empty = off.
    data_encryption_keys: str = ""
    # Hours between automatic purges of datasets past their retention period (0 = only manual purge).
    fingate_template_dir: str = ""  # folder with the official FINGate bulk templates (KC1.csv, KC2.csv, GT1.csv)
    retention_purge_hours: int = 6
    # Single sign-on with SAML 2.0 (ADFS, Entra ID, Okta, PingFederate, Shibboleth). Empty IdP SSO URL = off.
    saml_idp_entity_id: str = ""
    saml_idp_sso_url: str = ""
    saml_idp_cert: str = ""        # IdP signing certificate, PEM (\n escapes allowed)
    saml_sp_entity_id: str = ""    # defaults to the ACS URL
    saml_acs_url: str = ""         # https://<your host>/api/auth/saml/acs
    saml_email_attribute: str = "email"
    saml_button_label: str = "Sign in with SAML"

    @property
    def is_production(self) -> bool:
        return self.environment.lower() in ("production", "prod")


@lru_cache
def get_settings() -> Settings:
    return Settings()
