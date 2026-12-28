"""Render Weaver report identifiers on one physical line."""

_TABLE_MARKUP = str.maketrans(
    {char: f"&#{ord(char)};" for char in ":|`*_[]()~!#\\$<>&"}
)


def one_line(value: str) -> str:
    """Make control characters visible without changing printable text."""
    return "".join(char if char.isprintable() else ascii(char)[1:-1] for char in value)


def console_text(value: str) -> str:
    """Spell out delimiters of GitHub Actions commands on console streams."""
    return value.replace(":", r"\x3a").replace("[", r"\x5b")


def table_code(value: str) -> str:
    """Render literal text in a Markdown table cell."""
    return "<code>" + one_line(value).translate(_TABLE_MARKUP) + "</code>"
