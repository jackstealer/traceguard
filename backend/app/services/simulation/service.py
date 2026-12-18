"""Create a synthetic dataset through the same validation/import path as uploaded files."""
from sqlalchemy import insert
from sqlalchemy.orm import Session

from app.models import Dataset, SimulationExperiment, SimulationGroundTruth, User
from app.services import audit
from app.services.ingestion import importer
from app.services.ingestion.mapping import ACCOUNT_FIELDS, TRANSACTION_FIELDS
from app.services.ingestion.validation import validate_accounts, validate_transactions
from app.services.simulation.generator import GENERATOR_VERSION, SimConfig, fingerprint, generate


def create_synthetic_dataset(db: Session, user: User | None, cfg: SimConfig, name: str) -> tuple[Dataset, SimulationExperiment]:
    accounts_df, tx_df, truth = generate(cfg)
    acc_result = validate_accounts(accounts_df, {f: f for f in ACCOUNT_FIELDS if f in accounts_df.columns})
    tx_result = validate_transactions(tx_df, {f: f for f in TRANSACTION_FIELDS if f in tx_df.columns},
                                      default_currency=cfg.currency, source_timezone="Asia/Kolkata")
    if acc_result.errors or tx_result.errors:  # generator bug, not user error
        raise RuntimeError(f"Generator produced invalid rows: {(acc_result.errors + tx_result.errors)[:3]}")
    try:
        dataset = Dataset(name=name, source_type="synthetic", created_by=user.id if user else None,
                          description=f"Synthetic dataset, seed {cfg.seed}, generator v{GENERATOR_VERSION}. "
                                      "Clearly synthetic: no real people or accounts.")
        db.add(dataset)
        db.flush()
        importer.import_accounts(db, dataset, acc_result.records)
        importer.import_transactions(db, dataset, tx_result.records, None)
        exp = SimulationExperiment(dataset_id=dataset.id, name=name, seed=cfg.seed, config=cfg.to_dict(),
                                   generator_version=GENERATOR_VERSION, data_fingerprint=fingerprint(tx_df, truth),
                                   created_by=user.id if user else None)
        db.add(exp)
        db.flush()
        if truth:
            db.execute(insert(SimulationGroundTruth), [{**t, "experiment_id": exp.id} for t in truth])
        audit.record(db, user, "simulation.generated", "dataset", dataset.id, experiment_id=exp.id,
                     seed=cfg.seed, transactions=len(tx_df))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return dataset, exp
