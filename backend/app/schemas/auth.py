from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.security import BCRYPT_MAX_BYTES

RoleName = Literal["admin", "investigator", "reviewer", "viewer"]


def _password_ok(v: str) -> str:
    # bcrypt cannot hash more than 72 bytes; reject instead of failing with a server error.
    if len(v.encode()) > BCRYPT_MAX_BYTES:
        raise ValueError(f"Password must be at most {BCRYPT_MAX_BYTES} bytes (about 72 plain characters)")
    if v.strip() != v or not v.strip():
        raise ValueError("Password must not start or end with spaces")
    return v


class SignupRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9_.@+-]+$")
    password: str = Field(min_length=10, max_length=128)

    @field_validator("password")
    @classmethod
    def _check(cls, v: str) -> str:
        return _password_ok(v)


class RegisterRequest(SignupRequest):
    email: str | None = Field(default=None, max_length=255)
    role: RoleName | None = None  # only honoured when an admin registers someone


class LoginRequest(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=128)
    login_as: Literal["admin", "user"] | None = None  # which sign-in form was used; API clients may leave it out


class MfaLoginRequest(BaseModel):
    mfa_token: str
    code: str = Field(min_length=6, max_length=8)


class PasswordChange(BaseModel):
    current_password: str = Field(max_length=128)
    new_password: str = Field(min_length=10, max_length=128)

    @field_validator("new_password")
    @classmethod
    def _check(cls, v: str) -> str:
        return _password_ok(v)


class PasswordReset(BaseModel):
    new_password: str = Field(min_length=10, max_length=128)

    @field_validator("new_password")
    @classmethod
    def _check(cls, v: str) -> str:
        return _password_ok(v)


class UserUpdate(BaseModel):
    role: RoleName | None = None
    is_active: bool | None = None
    email: str | None = Field(default=None, max_length=255)


class TotpCode(BaseModel):
    code: str = Field(min_length=6, max_length=8)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    email: str | None
    role: str
    is_active: bool
    created_at: datetime
    mfa_enabled: bool = False
    last_login_at: datetime | None = None


class TokenOut(BaseModel):
    access_token: str | None = None
    token_type: str = "bearer"
    user: UserOut | None = None
    mfa_required: bool = False
    mfa_token: str | None = None
