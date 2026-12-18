"""Encrypt existing personal data in place, or re-encrypt it after a key rotation.

    python -m app.encrypt_data

Re-writes every protected column through its encrypting type, in batches, so it is safe to run more
than once. Run it after setting DATA_ENCRYPTION_KEYS (or after putting a new key first in the list)."""
from sqlalchemy import select, update

from app.core.crypto import fernet
from app.core.db import SessionLocal
from app.models import Account, Customer, Device, Transaction, User

PROTECTED = [(Transaction, ["meta", "reference"]), (Account, ["meta"]), (Customer, ["meta"]), (Device, ["meta"]),
             (User, ["totp_secret", "totp_pending"])]
BATCH = 2000


def main() -> None:
    if fernet() is None:
        raise SystemExit("Set DATA_ENCRYPTION_KEYS first")
    with SessionLocal() as db:
        for model, attrs in PROTECTED:
            cols = [getattr(model, a) for a in attrs]
            last, n = 0, 0
            while True:
                rows = db.execute(select(model.id, *cols).where(model.id > last).order_by(model.id).limit(BATCH)).all()
                if not rows:
                    break
                for row in rows:
                    db.execute(update(model).where(model.id == row[0]).values({a: row[i + 1] for i, a in enumerate(attrs)}))
                db.commit()
                last, n = rows[-1][0], n + len(rows)
            print(f"{model.__tablename__}: {n} rows re-encrypted")


if __name__ == "__main__":
    main()
