"""How Claude Code names the folder it keeps a project's sessions in (~/.claude/projects/<slug>).

Used by cccp and claude-mv. Checked against Claude Code 2.1.346.
"""
import re

SLUG_MAX = 200


def slugify(path: str) -> str:
    """Every non-alphanumeric character becomes '-'.

    Claude Code does this in JavaScript, per UTF-16 unit, so a character beyond U+FFFF (an emoji) gives
    '--'. A slug over 200 characters is cut to 200 and given '-' plus a hash of the path.
    """
    slug = raw_slug(path)
    if len(slug) <= SLUG_MAX:
        return slug
    return slug[:SLUG_MAX] + "-" + base36(abs(js_string_hash(path)))


def raw_slug(path: str) -> str:
    """The slug before Claude Code's length cut."""
    return re.sub(r"[^a-zA-Z0-9]", lambda m: "--" if ord(m.group()) > 0xFFFF else "-", path)


def js_string_hash(text: str) -> int:
    """JavaScript's classic string hash (h = h*31 + code unit, as a signed 32-bit int), over UTF-16 code units."""
    h = 0
    data = text.encode("utf-16-le", errors="surrogatepass")
    for i in range(0, len(data), 2):
        h = (h * 31 + int.from_bytes(data[i:i + 2], "little")) & 0xFFFFFFFF
    return h - (1 << 32) if h >= 1 << 31 else h


def base36(n: int) -> str:
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    out = ""
    while True:
        n, r = divmod(n, 36)
        out = digits[r] + out
        if not n:
            return out
