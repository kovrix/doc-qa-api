"""Turn the PostgreSQL URL a provider shows (Neon: postgresql://...?sslmode=require&channel_binding=
require) into one that SQLAlchemy and asyncpg accept.

SQLAlchemy passes every query parameter to asyncpg.connect() as a keyword argument, and asyncpg
knows `ssl`, not libpq's `sslmode`, and has no `channel_binding` at all. Either one in the URL fails
with "connect() got an unexpected keyword argument". Nothing here touches the network.
"""

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

DRIVER = "postgresql+asyncpg"
# libpq options that asyncpg.connect() has no keyword for (TLS is still enforced by `ssl`)
_UNSUPPORTED = frozenset({"channel_binding"})


def to_asyncpg_url(raw: str) -> str:
    """The same database as an asyncpg URL: driver postgresql+asyncpg, `sslmode` renamed to `ssl`
    (same values), `channel_binding` dropped. An `ssl` already present wins over `sslmode`; other
    parameters are left alone. Raises ValueError, without echoing the input (it holds a password).
    """
    if not raw.strip():
        raise ValueError("the database URL is empty")
    try:
        url = make_url(raw.strip())
    except ArgumentError:
        raise ValueError(
            "not a database URL (expected postgresql://user:password@host/db)"
        ) from None
    if url.get_backend_name() not in ("postgres", "postgresql"):
        raise ValueError(f"expected a PostgreSQL URL, got the {url.get_backend_name()!r} scheme")

    query = {k: v for k, v in url.query.items() if k not in _UNSUPPORTED}
    sslmode = query.pop("sslmode", None)
    if sslmode is not None:
        query.setdefault("ssl", sslmode)
    return url.set(drivername=DRIVER, query=query).render_as_string(hide_password=False)


def masked(url: str) -> str:
    """The URL with its password replaced by ***, safe to print."""
    return make_url(url).render_as_string(hide_password=True)
