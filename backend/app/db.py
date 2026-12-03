"""Database session/engine wiring.

SQLAlchemy keeps a Postgres swap as configuration (DATABASE_URL) not code.
"""

from __future__ import annotations

import os

from sqlalchemy import create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import settings


class Base(DeclarativeBase):
    pass


# How long a SQLite connection waits for another writer to finish before giving
# up with "database is locked" (the driver default is 5s).
SQLITE_BUSY_TIMEOUT_SECONDS = 30


def _sqlite_in_memory(url: str) -> bool:
    u = make_url(url)
    return (
        u.database in (None, "", ":memory:")
        or u.query.get("mode") == "memory"
        or (u.database or "").startswith("file::memory:")
    )


def _make_engine(url: str, journal_mode: str | None = None):
    journal_mode = journal_mode or settings.sqlite_journal_mode
    connect_args = {}
    is_sqlite = url.startswith("sqlite")
    if is_sqlite:
        connect_args = {"check_same_thread": False, "timeout": SQLITE_BUSY_TIMEOUT_SECONDS}
        # Ensure the sqlite directory exists for file-based URLs.
        path = url.split("sqlite:///")[-1]
        if path and path not in (":memory:",):
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    eng = create_engine(url, connect_args=connect_args, future=True)
    if is_sqlite:
        in_memory = _sqlite_in_memory(url)

        @event.listens_for(eng, "connect")
        def _sqlite_pragmas(dbapi_conn, _record):
            # WAL lets readers and the single writer proceed side by side, and
            # busy_timeout makes a writer wait for the lock instead of failing
            # fast. WAL needs a real file, so in-memory DBs keep their default.
            # On a network file share WAL can't work, so the journal mode is
            # configurable (TCO_SQLITE_JOURNAL_MODE; default WAL).
            # (foreign_keys is deliberately NOT enabled here.)
            cur = dbapi_conn.cursor()
            try:
                cur.execute(f"PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_SECONDS * 1000}")
                if not in_memory:
                    cur.execute(f"PRAGMA journal_mode={journal_mode}")
            finally:
                cur.close()

    return eng


engine = _make_engine(settings.database_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _default_sql(column) -> str | None:
    """SQL literal for a column's scalar Python default, or None (callable /
    no default -> add a nullable column)."""
    default = column.default
    if default is None or not getattr(default, "is_scalar", False):
        return None
    arg = default.arg
    if isinstance(arg, bool):
        return "1" if arg else "0"
    if isinstance(arg, (int, float)):
        return str(arg)
    if isinstance(arg, str):
        return "'" + arg.replace("'", "''") + "'"
    return None


def _auto_add_missing_columns(target_engine=None) -> None:
    """Additive schema reconciliation: ALTER TABLE ADD COLUMN for any model
    column missing from an existing table. create_all() never alters existing
    tables, so a persisted DB from an earlier version would otherwise be missing
    newer columns and every query against that table would fail."""
    from sqlalchemy import inspect, text

    eng = target_engine or engine
    inspector = inspect(eng)
    with eng.begin() as conn:
        for table_name, table in Base.metadata.tables.items():
            if not inspector.has_table(table_name):
                continue
            existing = {c["name"] for c in inspector.get_columns(table_name)}
            for column in table.columns:
                if column.name in existing:
                    continue
                col_type = column.type.compile(dialect=engine.dialect)
                ddl = f'ALTER TABLE "{table_name}" ADD COLUMN "{column.name}" {col_type}'
                default_sql = _default_sql(column)
                if default_sql is not None:
                    ddl += f" DEFAULT {default_sql}"
                conn.execute(text(ddl))


# Columns retired from the model, by explicit (table, column) — the mirror of
# additive reconciliation. A retired column must be physically dropped: the ORM
# no longer writes it, so a legacy NOT NULL (client-side default only) column
# would reject every new row, and a value the GUI can no longer surface would
# violate the no-hidden-data rule.
_RETIRED_COLUMNS: tuple[tuple[str, str], ...] = (
    ("current_microsoft_licenses", "price_basis"),
    # Current-line discount was annotation-only (never load-bearing). Superseded by
    # the explicit price override (price_override + overridden_price_annual), which
    # actually drives current spend. Dropped so the dead annotation can't linger.
    ("current_microsoft_licenses", "discount_pct"),
    # engagements.modeling_horizon_years was retired here, then reintroduced
    # with a real reader (the N-month headline) — the additive reconciliation
    # re-adds it (DEFAULT 3) on DBs that ran the retired version.
    ("global_defaults", "default_modeling_horizon_years"),
    ("third_party_products", "commitment_term_months"),  # collected, never read
    ("price_sync_settings", "redirect_uri"),             # never referenced at all
    # The automatic Business Premium swap, retired in favour of the persona
    # carve-out. The swap moved WHOLE personas under a 300-seat tenant cap, so any
    # persona larger than 300 could never move — at enterprise scale the toggle
    # could not change a single number. Carving N seats into a child persona
    # (Persona.parent_persona_id) expresses the same intent as real, visible data
    # the engine already knows how to cost, so these two toggles are dead weight.
    ("engagements", "bp_swap_enabled"),
    ("persona_scenarios", "bp_swap_optout"),
    # Users / Devices / Units on a third-party tool: never read by any calculation
    # (everything is per person, TARGET_SCHEMA D13) — removed with the walkthrough.
    ("third_party_products", "unit_basis"),
    # Engine outputs that were cached onto raw rows on every compute — including
    # GET readout views — so viewing wrote to the database. Results are now
    # calculated on read (services/results); nothing derived is stored on a raw
    # row, so nothing derived can go stale (TARGET_SCHEMA §1.2).
    ("persona_scenarios", "current_spend_annual"),
    ("persona_scenarios", "target_spend_annual"),
    ("persona_scenarios", "delta_annual"),
    ("product_dispositions", "displaced_users"),
    ("product_dispositions", "disposition"),
    ("product_dispositions", "residual_count"),
    ("product_dispositions", "residual_annual_cost"),
    # A tool's derived figures, stored on the raw row and refreshed by a normalizer
    # that could miss a change (an engagement default edit never reached existing
    # tools). They are interpreted from what was entered (TARGET_SCHEMA §4.5).
    ("third_party_products", "annual_cost"),
    ("third_party_products", "covered_count"),
    ("third_party_products", "per_unit_annual_cost"),
    ("third_party_products", "effective_annual_cost"),
    # Per-engagement readout colours: the practice brands the readout once, in
    # practice_branding (TARGET_SCHEMA D25); the engagement keeps only the
    # customer's logo.
    ("engagements", "brand_primary_color"),
    ("engagements", "brand_accent_color"),
    # The "respect the Business seat cap" toggle: the cap now always applies, in the
    # future state, and is met by a split a person confirms (TARGET_SCHEMA D27).
    ("engagements", "business_cap_enabled"),
)


def _preserve_manual_covers(target_engine=None) -> None:
    """Before the stored `third_party_products.covered_count` is dropped: a non-zero
    value that differs from the tagged personas' headcount, on a row with no
    override, becomes the explicit `covered_count_override`. This is exactly what
    the old startup backfill did on every start (for databases from before covers
    became derived, where such a value was typed), so dropping the column changes
    no number versus the version being upgraded from. Rows that already have an
    override, or whose value is the personas' sum, are untouched. A no-op once the
    column is gone."""
    from sqlalchemy import inspect, text

    eng = target_engine or engine
    inspector = inspect(eng)
    if not inspector.has_table("third_party_products"):
        return
    if "covered_count" not in {c["name"] for c in inspector.get_columns("third_party_products")}:
        return
    with eng.begin() as conn:
        conn.execute(text(
            "UPDATE third_party_products SET covered_count_override = covered_count "
            "WHERE covered_count_override IS NULL AND covered_count > 0 AND covered_count <> ("
            "  SELECT COALESCE(SUM(p.headcount), 0) FROM third_party_personas tp"
            "  JOIN personas p ON p.id = tp.persona_id"
            "  WHERE tp.third_party_product_id = third_party_products.id)"))


# Whole tables retired with their readers. Dropped at startup, after the columns.
_RETIRED_TABLES: tuple[str, ...] = (
    # The operator's keep-or-retire decision per tool (force full elimination with a
    # reason, or an intended residual). Displacement is like for like and the one
    # real question is asked as third_party_products.extra_seats_answer
    # (GUIDED_PLAN G7).
    "product_dispositions",
)


def _drop_retired_tables(target_engine=None) -> None:
    from sqlalchemy import inspect, text

    eng = target_engine or engine
    inspector = inspect(eng)
    with eng.begin() as conn:
        for table_name in _RETIRED_TABLES:
            if inspector.has_table(table_name) and table_name not in Base.metadata.tables:
                conn.execute(text(f'DROP TABLE "{table_name}"'))


def _drop_retired_columns(target_engine=None) -> None:
    from sqlalchemy import inspect, text

    eng = target_engine or engine
    inspector = inspect(eng)
    with eng.begin() as conn:
        for table_name, column_name in _RETIRED_COLUMNS:
            if not inspector.has_table(table_name):
                continue
            existing = {c["name"] for c in inspector.get_columns(table_name)}
            model_table = Base.metadata.tables.get(table_name)
            # Defensive: never drop a column the current model still maps.
            if column_name not in existing or (
                model_table is not None and column_name in model_table.columns
            ):
                continue
            conn.execute(text(f'ALTER TABLE "{table_name}" DROP COLUMN "{column_name}"'))


# Columns that became nullable: NULL now means "use the default" (TARGET_SCHEMA
# §1.2.2). A column created NOT NULL by an earlier version is rebuilt nullable,
# keeping every stored value exactly (a shape change, not a meaning change).
_RELAXED_NOT_NULL: tuple[tuple[str, str], ...] = (
    ("third_party_products", "tooling_pct"),
    # The engagement's inheritable settings (TARGET_SCHEMA §4.1): NULL = inherit the
    # install settings. Values stored before keep their meaning as explicit (§12).
    ("engagements", "global_tooling_pct"),
    ("engagements", "default_segment"),
    ("engagements", "default_term_duration"),
    ("engagements", "default_billing_plan"),
    ("engagements", "ecif_roi_conservative"),
    ("engagements", "ecif_roi_generous"),
)


def _relax_not_null(target_engine=None) -> None:
    from sqlalchemy import inspect, text

    eng = target_engine or engine
    inspector = inspect(eng)
    with eng.begin() as conn:
        for table_name, column_name in _RELAXED_NOT_NULL:
            if not inspector.has_table(table_name):
                continue
            col = next((c for c in inspector.get_columns(table_name) if c["name"] == column_name), None)
            if col is None or col["nullable"]:
                continue
            if eng.dialect.name == "sqlite":
                # SQLite can't drop NOT NULL in place: copy into a nullable column of
                # the same type, then swap it in under the original name.
                col_type = col["type"].compile(dialect=eng.dialect)
                tmp = f"{column_name}__relaxed"
                conn.execute(text(f'ALTER TABLE "{table_name}" ADD COLUMN "{tmp}" {col_type}'))
                conn.execute(text(f'UPDATE "{table_name}" SET "{tmp}" = "{column_name}"'))
                conn.execute(text(f'ALTER TABLE "{table_name}" DROP COLUMN "{column_name}"'))
                conn.execute(text(f'ALTER TABLE "{table_name}" RENAME COLUMN "{tmp}" TO "{column_name}"'))
            else:
                conn.execute(text(f'ALTER TABLE "{table_name}" ALTER COLUMN "{column_name}" DROP NOT NULL'))


def init_db() -> None:
    # Import models so they register on Base.metadata, then create tables.
    from . import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    _auto_add_missing_columns()
    _preserve_manual_covers()
    _drop_retired_columns()
    _drop_retired_tables()
    _relax_not_null()
