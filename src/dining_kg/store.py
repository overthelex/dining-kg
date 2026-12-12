"""Where the tables of a world are read from.

A world is named by one string:

  pg:<schema>     a schema of the PostgreSQL database in DINING_PG_DSN (environment or .env)
  <folder>        a folder of Parquet files, as ``dining-kg generate`` writes it

Both give the same rows in the same order: ``load`` keeps the row order of every Parquet file in a
``_row`` column and every read is ordered by it, so a run on the database repeats a run on the files.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

DSN_ENV = "DINING_PG_DSN"
# table -> (columns that identify a row, other columns worth an index)
TABLES = {
    "restaurant": (["id"], [["metro"], ["lat", "lon"]]),
    "menu_line": (["dish_id"], [["restaurant_id"]]),
    "menu_delta": (None, [["restaurant_id"]]),
    "truth_dish": (["dish_id"], []),
    "truth_hours": (["restaurant_id"], []),
    "truth_visit": (["user_id", "seq"], [["restaurant_id"]]),
    "user": (["id"], [["metro"]]),
    "request": (["id"], [["user_id"]]),
    "reservation": (["id"], [["user_id"], ["restaurant_id"]]),
    "transaction": (["id"], [["user_id"]]),
}
_NAME = re.compile(r"[a-z_][a-z0-9_]*\Z")


def default_world() -> str:
    """The database when one is configured, else the folder ``dining-kg generate`` writes by default."""
    _env()
    return "pg:real_world_v2" if os.environ.get(DSN_ENV) else "data/world"


def _env() -> None:
    from .llm import load_env
    load_env()


def _connect():
    _env()
    dsn = os.environ.get(DSN_ENV)
    if not dsn:
        raise SystemExit(f"{DSN_ENV} is not set: put the PostgreSQL connection string in .env, "
                         "or pass a folder of Parquet files as the world")
    try:
        import psycopg
    except ImportError:
        raise SystemExit("reading a world from PostgreSQL needs psycopg: pip install 'dining-kg[pg]'")
    return psycopg.connect(dsn)


def _ident(name: str) -> str:
    if not _NAME.match(name):
        raise ValueError(f"not a plain lower-case name: {name!r}")
    return f'"{name}"'


class World:
    """One world, read table by table. ``name`` labels result files, as the folder name always did."""

    def __init__(self, spec):
        s = str(spec)
        self.schema = s[3:] if s.startswith("pg:") else None
        self.path = None if self.schema else Path(s)
        self.name = self.schema or self.path.name
        if self.schema:
            _ident(self.schema)
        self._con = None

    @classmethod
    def of(cls, world) -> "World":
        return world if isinstance(world, cls) else cls(world)

    def __str__(self) -> str:
        return f"pg:{self.schema}" if self.schema else str(self.path)

    def table(self, name: str, columns: list[str] | None = None) -> list[dict]:
        """Every row of a table as a dict, in the order the world was generated."""
        if not self.schema:
            return pq.read_table(self.path / f"{name}.parquet", columns=columns).to_pylist()
        cols, rows = self._select(name, columns)
        return [dict(zip(cols, r)) for r in rows]

    def column(self, name: str, column: str) -> list:
        """One column of a table as a list."""
        if not self.schema:
            return pq.read_table(self.path / f"{name}.parquet", columns=[column]).column(0).to_pylist()
        return [r[0] for r in self._select(name, [column])[1]]

    def _select(self, name: str, columns: list[str] | None):
        if self._con is None or self._con.closed:
            self._con = _connect()
        with self._con.cursor() as cur:
            if columns is None:
                cur.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = %s "
                            "AND table_name = %s AND column_name <> '_row' ORDER BY ordinal_position",
                            (self.schema, name))
                columns = [r[0] for r in cur.fetchall()]
                if not columns:
                    raise SystemExit(f"no table {self.schema}.{name} in the database")
            cur.execute(f"SELECT {', '.join(_ident(c) for c in columns)} "
                        f"FROM {_ident(self.schema)}.{_ident(name)} ORDER BY _row")
            rows = cur.fetchall()
        self._con.rollback()                      # reads only: leave no transaction open
        return columns, rows


def table(world, name: str, columns: list[str] | None = None) -> list[dict]:
    return World.of(world).table(name, columns)


def column(world, name: str, col: str) -> list:
    return World.of(world).column(name, col)


def _pg_type(t: pa.DataType) -> str:
    if pa.types.is_list(t) or pa.types.is_large_list(t):
        return _pg_type(t.value_type) + "[]"
    if pa.types.is_integer(t):
        return "bigint"
    if pa.types.is_floating(t):
        return "double precision"
    if pa.types.is_boolean(t):
        return "boolean"
    if pa.types.is_string(t) or pa.types.is_large_string(t):
        return "text"
    raise ValueError(f"no PostgreSQL type chosen for {t}")


def load(folder: str | Path, schema: str | None = None) -> dict:
    """Copy a folder of Parquet files into a schema (replacing it); returns rows per table."""
    folder = Path(folder)
    schema = schema or folder.name
    sch, counts = _ident(schema), {}
    with _connect() as con:
        con.execute(f"DROP SCHEMA IF EXISTS {sch} CASCADE")
        con.execute(f"CREATE SCHEMA {sch}")
        for f in sorted(folder.glob("*.parquet")):
            name, pf = f.stem, pq.ParquetFile(f)
            tbl = f"{sch}.{_ident(name)}"
            cols = [(c.name, _pg_type(c.type)) for c in pf.schema_arrow]
            con.execute(f"CREATE TABLE {tbl} (_row bigint PRIMARY KEY, "
                        + ", ".join(f"{_ident(c)} {t}" for c, t in cols) + ")")
            n = 0
            with con.cursor() as cur, cur.copy(f"COPY {tbl} FROM STDIN") as cp:
                for batch in pf.iter_batches(batch_size=50_000):
                    for row in zip(*(batch.column(i).to_pylist() for i in range(batch.num_columns))):
                        cp.write_row((n, *row))
                        n += 1
            key, indexes = TABLES.get(name, (None, []))
            if key:
                con.execute(f"CREATE UNIQUE INDEX ON {tbl} ({', '.join(_ident(c) for c in key)})")
            for ix in indexes:
                con.execute(f"CREATE INDEX ON {tbl} ({', '.join(_ident(c) for c in ix)})")
            con.execute(f"ANALYZE {tbl}")
            con.commit()
            counts[name] = n
    return counts
