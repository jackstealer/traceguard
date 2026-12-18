"""Safe upload storage and parsing. Files are stored under DATA_DIR/uploads/<sha256>.<ext>;
the client-supplied name is only kept as a label, never used as a path."""
import hashlib
import tempfile
from pathlib import Path

import pandas as pd
from fastapi import UploadFile

from app.core.config import get_settings

ALLOWED = {".csv": "csv", ".parquet": "parquet", ".pq": "parquet"}


class UploadError(ValueError):
    pass


def upload_dir() -> Path:
    d = Path(get_settings().data_dir) / "uploads"
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_upload(file: UploadFile) -> tuple[Path, str, str, int]:
    """Stream to disk with a size cap. Returns (path, sha256, format, size)."""
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED:
        raise UploadError("Only .csv and .parquet files are supported")
    fmt = ALLOWED[ext]
    limit = get_settings().max_upload_mb * 1024 * 1024
    digest, size = hashlib.sha256(), 0
    with tempfile.NamedTemporaryFile(dir=upload_dir(), delete=False) as tmp:
        while chunk := file.file.read(1024 * 1024):
            size += len(chunk)
            if size > limit:
                tmp.close()
                Path(tmp.name).unlink(missing_ok=True)
                raise UploadError(f"File exceeds the {get_settings().max_upload_mb} MB upload limit")
            digest.update(chunk)
            tmp.write(chunk)
    if size == 0:
        Path(tmp.name).unlink(missing_ok=True)
        raise UploadError("File is empty")
    sha = digest.hexdigest()
    final = upload_dir() / f"{sha}.{fmt}"
    if final.exists():
        Path(tmp.name).unlink()
    else:
        Path(tmp.name).replace(final)
    if fmt == "parquet" and final.open("rb").read(4) != b"PAR1":
        raise UploadError("File has a .parquet extension but is not a Parquet file")
    return final, sha, fmt, size


def stored_path(sha: str, fmt: str) -> Path:
    return upload_dir() / f"{sha}.{fmt}"


CHUNK_ROWS = 50_000


def _csv_encoding(path: Path) -> str:
    import codecs
    dec = codecs.getincrementaldecoder("utf-8")()
    try:
        with path.open("rb") as f:
            while block := f.read(1 << 20):
                dec.decode(block)
            dec.decode(b"", final=True)
        return "utf-8-sig"
    except UnicodeDecodeError:
        return "latin-1"


def iter_frames(path: Path, fmt: str, chunk_rows: int | None = None):
    """Yield the file as string-typed frames of at most chunk_rows rows, so memory use stays flat
    however large the upload is."""
    chunk_rows = chunk_rows or CHUNK_ROWS
    try:
        if fmt == "csv":
            # Pick the encoding before parsing: a decode error half-way would otherwise repeat chunks.
            enc = _csv_encoding(path)
            with pd.read_csv(path, dtype=str, keep_default_na=False, encoding=enc, on_bad_lines="error",
                             engine="c", chunksize=chunk_rows) as reader:
                yield from reader
            return
        import pyarrow.parquet as pq
        for batch in pq.ParquetFile(path).iter_batches(batch_size=chunk_rows):
            df = batch.to_pandas()
            yield df.astype(object).where(df.notna(), "").astype(str)
    except (pd.errors.ParserError, pd.errors.EmptyDataError, ValueError, OSError) as e:
        raise UploadError(f"Could not parse file: {e}") from e


def read_frame(path: Path, fmt: str, nrows: int | None = None) -> pd.DataFrame:
    """Every column as string; nothing is evaluated or type-guessed."""
    try:
        if fmt == "csv":
            for enc in ("utf-8-sig", "latin-1"):
                try:
                    return pd.read_csv(path, dtype=str, keep_default_na=False, nrows=nrows,
                                       encoding=enc, on_bad_lines="error", engine="c")
                except UnicodeDecodeError:
                    continue
        df = pd.read_parquet(path)
        if nrows is not None:
            df = df.head(nrows)
        return df.astype(object).where(df.notna(), "").astype(str)
    except (pd.errors.ParserError, pd.errors.EmptyDataError, ValueError, OSError) as e:
        raise UploadError(f"Could not parse file: {e}") from e
