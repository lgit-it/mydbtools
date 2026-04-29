#!/usr/bin/env python3
"""
Esporta la struttura di un database Microsoft SQL Server in:
1) un file Markdown tabellare (colonne, chiavi, indici, descrizioni)
2) un file Mermaid ER diagram con relazioni tra tabelle.

Dipendenze:
    pip install pyodbc

Esempio:
    python mssql_schema_export.py \
      --server localhost --database MyDb --username sa --password secret \
      --output-md schema.md --output-mermaid schema.mmd
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pyodbc


@dataclass
class ColumnInfo:
    schema_name: str
    table_name: str
    column_name: str
    ordinal_position: int
    data_type: str
    max_length: Optional[int]
    precision: Optional[int]
    scale: Optional[int]
    is_nullable: bool
    default_definition: Optional[str]
    description: Optional[str]
    is_primary_key: bool


@dataclass
class ForeignKeyInfo:
    fk_name: str
    from_schema: str
    from_table: str
    from_column: str
    to_schema: str
    to_table: str
    to_column: str


@dataclass
class IndexInfo:
    schema_name: str
    table_name: str
    index_name: str
    is_unique: bool
    is_primary_key: bool
    index_type: str
    columns: str


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Esporta definizioni tabelle MSSQL in Markdown + Mermaid"
    )
    parser.add_argument("--server", required=True, help="Host o host\\instance di SQL Server")
    parser.add_argument("--database", required=True, help="Nome database")
    parser.add_argument("--username", help="Username SQL Server")
    parser.add_argument("--password", help="Password SQL Server")
    parser.add_argument(
        "--driver",
        default="ODBC Driver 18 for SQL Server",
        help="Driver ODBC (default: ODBC Driver 18 for SQL Server)",
    )
    parser.add_argument(
        "--trusted-connection",
        action="store_true",
        help="Usa autenticazione integrata Windows (ignora username/password)",
    )
    parser.add_argument(
        "--output-md",
        default="mssql_schema.md",
        help="Percorso file output markdown",
    )
    parser.add_argument(
        "--output-mermaid",
        default="mssql_schema.mmd",
        help="Percorso file output mermaid",
    )
    parser.add_argument(
        "--schemas",
        nargs="*",
        help="Lista schemi da includere (es. dbo sales). Se omesso include tutti gli schemi utente.",
    )
    return parser.parse_args()


def build_connection_string(args: argparse.Namespace) -> str:
    base = (
        f"DRIVER={{{args.driver}}};"
        f"SERVER={args.server};"
        f"DATABASE={args.database};"
        "TrustServerCertificate=yes;"
    )
    if args.trusted_connection:
        return base + "Trusted_Connection=yes;"

    if not args.username or not args.password:
        raise ValueError("Se non usi --trusted-connection devi specificare --username e --password")

    return base + f"UID={args.username};PWD={args.password};"


def schema_filter_clause(schemas: Optional[List[str]]) -> Tuple[str, List[str]]:
    if not schemas:
        return "", []
    placeholders = ",".join("?" for _ in schemas)
    return f" AND s.name IN ({placeholders})", schemas


def fetch_columns(cursor: pyodbc.Cursor, schemas: Optional[List[str]]) -> List[ColumnInfo]:
    schema_clause, params = schema_filter_clause(schemas)
    query = f"""
        SELECT
            s.name AS schema_name,
            t.name AS table_name,
            c.name AS column_name,
            c.column_id AS ordinal_position,
            ty.name AS data_type,
            c.max_length,
            c.precision,
            c.scale,
            c.is_nullable,
            dc.definition AS default_definition,
            CAST(ep.value AS NVARCHAR(MAX)) AS description,
            CASE WHEN pkc.column_id IS NULL THEN 0 ELSE 1 END AS is_primary_key
        FROM sys.tables t
        INNER JOIN sys.schemas s ON t.schema_id = s.schema_id
        INNER JOIN sys.columns c ON t.object_id = c.object_id
        INNER JOIN sys.types ty ON c.user_type_id = ty.user_type_id
        LEFT JOIN sys.default_constraints dc ON c.default_object_id = dc.object_id
        LEFT JOIN sys.extended_properties ep
            ON ep.major_id = c.object_id
           AND ep.minor_id = c.column_id
           AND ep.name = 'MS_Description'
        LEFT JOIN (
            SELECT ic.object_id, ic.column_id
            FROM sys.indexes i
            INNER JOIN sys.index_columns ic
                ON i.object_id = ic.object_id
               AND i.index_id = ic.index_id
            WHERE i.is_primary_key = 1
        ) pkc
            ON pkc.object_id = c.object_id
           AND pkc.column_id = c.column_id
        WHERE t.is_ms_shipped = 0
          {schema_clause}
        ORDER BY s.name, t.name, c.column_id;
    """
    rows = cursor.execute(query, params).fetchall()
    return [
        ColumnInfo(
            schema_name=r.schema_name,
            table_name=r.table_name,
            column_name=r.column_name,
            ordinal_position=r.ordinal_position,
            data_type=r.data_type,
            max_length=r.max_length,
            precision=r.precision,
            scale=r.scale,
            is_nullable=bool(r.is_nullable),
            default_definition=r.default_definition,
            description=r.description,
            is_primary_key=bool(r.is_primary_key),
        )
        for r in rows
    ]


def fetch_foreign_keys(cursor: pyodbc.Cursor, schemas: Optional[List[str]]) -> List[ForeignKeyInfo]:
    schema_clause, params = schema_filter_clause(schemas)
    query = f"""
        SELECT
            fk.name AS fk_name,
            s_from.name AS from_schema,
            t_from.name AS from_table,
            c_from.name AS from_column,
            s_to.name AS to_schema,
            t_to.name AS to_table,
            c_to.name AS to_column
        FROM sys.foreign_keys fk
        INNER JOIN sys.foreign_key_columns fkc ON fk.object_id = fkc.constraint_object_id
        INNER JOIN sys.tables t_from ON fkc.parent_object_id = t_from.object_id
        INNER JOIN sys.schemas s_from ON t_from.schema_id = s_from.schema_id
        INNER JOIN sys.columns c_from
            ON c_from.object_id = t_from.object_id
           AND c_from.column_id = fkc.parent_column_id
        INNER JOIN sys.tables t_to ON fkc.referenced_object_id = t_to.object_id
        INNER JOIN sys.schemas s_to ON t_to.schema_id = s_to.schema_id
        INNER JOIN sys.columns c_to
            ON c_to.object_id = t_to.object_id
           AND c_to.column_id = fkc.referenced_column_id
        WHERE t_from.is_ms_shipped = 0
          AND t_to.is_ms_shipped = 0
          {schema_clause}
        ORDER BY s_from.name, t_from.name, fk.name, fkc.constraint_column_id;
    """
    rows = cursor.execute(query, params).fetchall()
    return [
        ForeignKeyInfo(
            fk_name=r.fk_name,
            from_schema=r.from_schema,
            from_table=r.from_table,
            from_column=r.from_column,
            to_schema=r.to_schema,
            to_table=r.to_table,
            to_column=r.to_column,
        )
        for r in rows
    ]


def fetch_indexes(cursor: pyodbc.Cursor, schemas: Optional[List[str]]) -> List[IndexInfo]:
    schema_clause, params = schema_filter_clause(schemas)
    query = f"""
        SELECT
            s.name AS schema_name,
            t.name AS table_name,
            i.name AS index_name,
            i.is_unique,
            i.is_primary_key,
            i.type_desc AS index_type,
            STRING_AGG(c.name + CASE WHEN ic.is_descending_key = 1 THEN ' DESC' ELSE ' ASC' END, ', ')
                WITHIN GROUP (ORDER BY ic.key_ordinal) AS columns
        FROM sys.tables t
        INNER JOIN sys.schemas s ON t.schema_id = s.schema_id
        INNER JOIN sys.indexes i ON t.object_id = i.object_id
        INNER JOIN sys.index_columns ic
            ON i.object_id = ic.object_id
           AND i.index_id = ic.index_id
        INNER JOIN sys.columns c
            ON c.object_id = ic.object_id
           AND c.column_id = ic.column_id
        WHERE t.is_ms_shipped = 0
          AND i.name IS NOT NULL
          AND ic.key_ordinal > 0
          {schema_clause}
        GROUP BY s.name, t.name, i.name, i.is_unique, i.is_primary_key, i.type_desc
        ORDER BY s.name, t.name, i.is_primary_key DESC, i.name;
    """
    rows = cursor.execute(query, params).fetchall()
    return [
        IndexInfo(
            schema_name=r.schema_name,
            table_name=r.table_name,
            index_name=r.index_name,
            is_unique=bool(r.is_unique),
            is_primary_key=bool(r.is_primary_key),
            index_type=r.index_type,
            columns=r.columns,
        )
        for r in rows
    ]


def format_data_type(col: ColumnInfo) -> str:
    dt = col.data_type.lower()
    if dt in {"varchar", "char", "varbinary", "binary", "nvarchar", "nchar"}:
        if col.max_length is None:
            return col.data_type
        length = "MAX" if col.max_length == -1 else str(col.max_length // 2 if dt.startswith("n") else col.max_length)
        return f"{col.data_type}({length})"
    if dt in {"decimal", "numeric"} and col.precision is not None and col.scale is not None:
        return f"{col.data_type}({col.precision},{col.scale})"
    return col.data_type


def write_markdown(path: Path, columns: List[ColumnInfo], fks: List[ForeignKeyInfo], indexes: List[IndexInfo]) -> None:
    by_table: Dict[Tuple[str, str], List[ColumnInfo]] = defaultdict(list)
    for c in columns:
        by_table[(c.schema_name, c.table_name)].append(c)

    fk_by_table: Dict[Tuple[str, str], List[ForeignKeyInfo]] = defaultdict(list)
    for fk in fks:
        fk_by_table[(fk.from_schema, fk.from_table)].append(fk)

    idx_by_table: Dict[Tuple[str, str], List[IndexInfo]] = defaultdict(list)
    for idx in indexes:
        idx_by_table[(idx.schema_name, idx.table_name)].append(idx)

    lines: List[str] = ["# Struttura database", ""]

    for key in sorted(by_table.keys()):
        schema_name, table_name = key
        lines.append(f"## {schema_name}.{table_name}")
        lines.append("")
        lines.append("| # | Campo | Tipo | Null | PK | Default | Descrizione |")
        lines.append("|---:|---|---|:---:|:---:|---|---|")
        for c in sorted(by_table[key], key=lambda x: x.ordinal_position):
            default_txt = (c.default_definition or "").replace("|", "\\|")
            desc_txt = (c.description or "").replace("|", "\\|")
            lines.append(
                f"| {c.ordinal_position} | {c.column_name} | {format_data_type(c)} | "
                f"{'YES' if c.is_nullable else 'NO'} | {'✅' if c.is_primary_key else ''} | "
                f"{default_txt} | {desc_txt} |"
            )

        table_indexes = idx_by_table.get(key, [])
        if table_indexes:
            lines.append("")
            lines.append("**Indici**")
            lines.append("")
            lines.append("| Nome indice | Tipo | Unico | PK | Colonne |")
            lines.append("|---|---|:---:|:---:|---|")
            for idx in table_indexes:
                lines.append(
                    f"| {idx.index_name} | {idx.index_type} | {'YES' if idx.is_unique else 'NO'} | "
                    f"{'YES' if idx.is_primary_key else 'NO'} | {idx.columns} |"
                )

        table_fks = fk_by_table.get(key, [])
        if table_fks:
            lines.append("")
            lines.append("**Chiavi esterne**")
            lines.append("")
            lines.append("| Nome FK | Colonna | Riferisce a |")
            lines.append("|---|---|---|")
            for fk in table_fks:
                lines.append(
                    f"| {fk.fk_name} | {fk.from_column} | {fk.to_schema}.{fk.to_table}({fk.to_column}) |"
                )

        lines.append("")

    path.write_text("\n".join(lines), encoding="utf-8")


def write_mermaid(path: Path, columns: List[ColumnInfo], fks: List[ForeignKeyInfo]) -> None:
    by_table: Dict[Tuple[str, str], List[ColumnInfo]] = defaultdict(list)
    for c in columns:
        by_table[(c.schema_name, c.table_name)].append(c)

    lines = ["erDiagram", ""]

    for (schema_name, table_name), cols in sorted(by_table.items()):
        entity = f"{schema_name}_{table_name}".replace(".", "_")
        lines.append(f"    {entity} {{")
        for c in sorted(cols, key=lambda x: x.ordinal_position):
            markers = []
            if c.is_primary_key:
                markers.append("PK")
            nullable = "NULL" if c.is_nullable else "NOT_NULL"
            markers.append(nullable)
            lines.append(f"        {c.data_type} {c.column_name} {' '.join(markers)}")
        lines.append("    }")
        lines.append("")

    rel_group: Dict[str, List[ForeignKeyInfo]] = defaultdict(list)
    for fk in fks:
        rel_group[fk.fk_name].append(fk)

    for fk_name, fk_cols in sorted(rel_group.items()):
        first = fk_cols[0]
        left = f"{first.to_schema}_{first.to_table}".replace(".", "_")
        right = f"{first.from_schema}_{first.from_table}".replace(".", "_")
        label = ", ".join(f"{c.from_column}->{c.to_column}" for c in fk_cols)
        lines.append(f"    {left} ||--o{{ {right} : \"{fk_name}: {label}\"")

    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    args = parse_args()
    conn_str = build_connection_string(args)

    with pyodbc.connect(conn_str) as conn:
        cursor = conn.cursor()
        cols = fetch_columns(cursor, args.schemas)
        fks = fetch_foreign_keys(cursor, args.schemas)
        idxs = fetch_indexes(cursor, args.schemas)

    write_markdown(Path(args.output_md), cols, fks, idxs)
    write_mermaid(Path(args.output_mermaid), cols, fks)

    print(f"Creato: {args.output_md}")
    print(f"Creato: {args.output_mermaid}")


if __name__ == "__main__":
    main()
