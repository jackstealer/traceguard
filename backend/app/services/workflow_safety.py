def safe_cell(value) -> str:
    """Neutralise spreadsheet formula injection in exported CSVs."""
    s = "" if value is None else str(value)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s
