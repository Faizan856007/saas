def safe_row(values: list) -> list:
    """Stop spreadsheet apps from running user-supplied text as a formula."""
    return [f"'{v}" if isinstance(v, str) and v.startswith(("=", "+", "-", "@", "\t", "\r")) else v for v in values]
