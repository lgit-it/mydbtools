#!/usr/bin/env python3
import os
import sys
import sqlite3
import pyodbc
import difflib

SIMILARITY_THRESHOLD = 0.8  # soglia per accettare l'assonanza tra nomi di colonne

def main():
    # Recupero dei parametri di connessione a MS SQL (e Odoo se necessari)
    mssql_server = os.getenv("MSSQL_SERVER")      # Es: SERVERNOME
    mssql_port = os.getenv("MSSQL_PORT", "1433")    # Es: 1433 (default)
    mssql_db = os.getenv("MSSQL_DB")                # Es: DatabaseName
    mssql_user = os.getenv("MSSQL_USER")            # Es: sa
    mssql_password = os.getenv("MSSQL_PASSWORD")    # Es: Password

    # Parametri per Odoo (se richiesti)
    odoo_url = os.getenv("ODOO_URL")
    db_name = os.getenv("ODOO_DB")
    odoo_user = os.getenv("ODOO_USER")
    odoo_password = os.getenv("ODOO_PASSWORD")

    # Verifica che tutti i parametri necessari siano definiti
    if (
        not mssql_server
        or not mssql_db
        or not mssql_user
        or not mssql_password
        or not odoo_url
        or not db_name
        or not odoo_user
        or not odoo_password
    ):
        print("Errore: Parametri di connessione a MS SQL o Odoo non definiti.")
        sys.exit(1)

    # Connessione a MS SQL tramite pyodbc
    if (mssql_user == "integrated_user"):
        conn_str = (
            f"DRIVER=ODBC Driver 18 for SQL Server;TrustServerCertificate=yes;"
            f"SERVER={mssql_server},{mssql_port};"
            f"DATABASE={mssql_db};"
            f"Trusted_Connection=yes;"
        )
    else:
        conn_str = (
            f"DRIVER=ODBC Driver 18 for SQL Server;TrustServerCertificate=yes;"
            f"SERVER={mssql_server},{mssql_port};"
            f"DATABASE={mssql_db};"
            f"UID={mssql_user};"
            f"PWD={mssql_password}"
        )
    try:
        mssql_conn = pyodbc.connect(conn_str)
    except Exception as e:
        print(f"Errore di connessione a MS SQL: {e}")
        sys.exit(1)

    mssql_cursor = mssql_conn.cursor()

    # Connessione al database SQLite dove salvare l'analisi
    sqlite_conn = sqlite3.connect("analisi_db.sqlite")
    sqlite_cursor = sqlite_conn.cursor()

    # Creazione delle tabelle in SQLite

    # Tabella per l'elenco delle tabelle analizzate
    sqlite_cursor.execute("""
        CREATE TABLE IF NOT EXISTS tables (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            table_schema TEXT,
            table_name TEXT,
            row_count INTEGER
        )
    """)

    # Tabella per i campi con statistiche e tipologia
    sqlite_cursor.execute("""
        CREATE TABLE IF NOT EXISTS fields (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            table_id INTEGER,
            column_name TEXT,
            data_type TEXT,
            null_count INTEGER,
            non_null_count INTEGER,
            unique_count INTEGER,
            total_count INTEGER,
            FOREIGN KEY (table_id) REFERENCES tables(id)
        )
    """)

    # Tabella per le relazioni tra tabelle
    sqlite_cursor.execute("""
        CREATE TABLE IF NOT EXISTS relations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_table_id INTEGER,
            source_column TEXT,
            target_table_id INTEGER,
            target_column TEXT,
            relation_type TEXT,   -- 'foreign_key' o 'assonance'
            inconsistency_count INTEGER,
            FOREIGN KEY (source_table_id) REFERENCES tables(id),
            FOREIGN KEY (target_table_id) REFERENCES tables(id)
        )
    """)
    sqlite_conn.commit()

    # Dizionari per memorizzare mapping e informazioni sui campi
    tables_mapping = {}    # chiave: (schema, table_name) -> id in SQLite
    fields_info = {}       # chiave: (schema, table_name) -> lista di (column_name, data_type)

    # Recupera l'elenco delle tabelle presenti in MS SQL
    mssql_cursor.execute("""
        SELECT TABLE_SCHEMA, TABLE_NAME 
        FROM INFORMATION_SCHEMA.TABLES 
        WHERE TABLE_TYPE='BASE TABLE'
    """)
    tables = mssql_cursor.fetchall()

    for table in tables:
        table_schema, table_name = table
        full_table_name = f"[{table_schema}].[{table_name}]"
        # Conta il numero di righe della tabella
        try:
            mssql_cursor.execute(f"SELECT COUNT(*) FROM {full_table_name}")
            row_count = mssql_cursor.fetchone()[0]
        except Exception as e:
            print(f"Errore nel conteggio delle righe per {full_table_name}: {e}")
            row_count = None

        # Inserisce le informazioni della tabella in SQLite e salva il mapping
        sqlite_cursor.execute(
            "INSERT INTO tables (table_schema, table_name, row_count) VALUES (?, ?, ?)",
            (table_schema, table_name, row_count)
        )
        sqlite_conn.commit()
        table_id = sqlite_cursor.lastrowid
        tables_mapping[(table_schema, table_name)] = table_id

        # Recupera le colonne e il tipo di dato per la tabella
        mssql_cursor.execute("""
            SELECT COLUMN_NAME, DATA_TYPE 
            FROM INFORMATION_SCHEMA.COLUMNS 
            WHERE TABLE_SCHEMA = ? AND TABLE_NAME = ?
        """, (table_schema, table_name))
        columns = mssql_cursor.fetchall()
        fields_info[(table_schema, table_name)] = []

        for col in columns:
            column_name, data_type = col
            fields_info[(table_schema, table_name)].append((column_name, data_type))
            try:
                if data_type.lower() in ('ntext'):
                    column_name_computable  = f"convert(NVARCHAR(4000), [{column_name}])"
                else:
                    column_name_computable = f"[{column_name}]"
                query = f"""
                    SELECT 
                        COUNT(*) AS total,
                        COUNT([{column_name}]) AS non_null,
                        COUNT(DISTINCT [{column_name}]) AS unique_count 
                    FROM {full_table_name}
                """
                mssql_cursor.execute(query)
                result = mssql_cursor.fetchone()
                total = result[0]
                non_null = result[1]
                unique_count = result[2]
                null_count = total - non_null
            except Exception as e:
                print(f"Errore nell'analisi della colonna {column_name} ({data_type}) in {full_table_name}: {e}")
                total = non_null = unique_count = null_count = None

            # Inserisce le statistiche del campo in SQLite
            sqlite_cursor.execute(
                """INSERT INTO fields (table_id, column_name, data_type, null_count, non_null_count, unique_count, total_count)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (table_id, column_name, data_type, null_count, non_null, unique_count, total)
            )
            sqlite_conn.commit()

    # Recupera le chiavi primarie per ciascuna tabella
    primary_keys = {}  # mapping: (schema, table_name) -> set di colonne primarie
    mssql_cursor.execute("""
        SELECT tc.TABLE_SCHEMA, tc.TABLE_NAME, kcu.COLUMN_NAME 
        FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS tc
        JOIN INFORMATION_SCHEMA.KEY_COLUMN_USAGE kcu ON tc.CONSTRAINT_NAME = kcu.CONSTRAINT_NAME
        WHERE tc.CONSTRAINT_TYPE = 'PRIMARY KEY'
    """)
    pk_rows = mssql_cursor.fetchall()
    for row in pk_rows:
        schema, table, column = row
        key = (schema, table)
        if key not in primary_keys:
            primary_keys[key] = set()
        primary_keys[key].add(column)

    # Set per tenere traccia delle relazioni esplicite già registrate
    explicit_relations = set()  # tuple (source_schema, source_table, source_column, target_schema, target_table, target_column)

    # Recupera le relazioni di foreign key esplicite
    mssql_cursor.execute("""
        SELECT 
            fk.TABLE_SCHEMA AS FK_SCHEMA,
            fk.TABLE_NAME AS FK_TABLE,
            fk.COLUMN_NAME AS FK_COLUMN,
            pk.TABLE_SCHEMA AS PK_SCHEMA,
            pk.TABLE_NAME AS PK_TABLE,
            pk.COLUMN_NAME AS PK_COLUMN
        FROM INFORMATION_SCHEMA.REFERENTIAL_CONSTRAINTS rc
        JOIN INFORMATION_SCHEMA.KEY_COLUMN_USAGE fk ON rc.CONSTRAINT_NAME = fk.CONSTRAINT_NAME
        JOIN INFORMATION_SCHEMA.KEY_COLUMN_USAGE pk ON rc.UNIQUE_CONSTRAINT_NAME = pk.CONSTRAINT_NAME
    """)
    fk_rows = mssql_cursor.fetchall()

    for row in fk_rows:
        fk_schema, fk_table, fk_column, pk_schema, pk_table, pk_column = row
        explicit_relations.add((fk_schema, fk_table, fk_column, pk_schema, pk_table, pk_column))
        # Mappa ai rispettivi id in SQLite
        source_id = tables_mapping.get((fk_schema, fk_table))
        target_id = tables_mapping.get((pk_schema, pk_table))
        if source_id is None or target_id is None:
            continue
        # Verifica la coerenza: conta le righe nella tabella figlia che non hanno corrispondenza nella tabella padre
        full_fk_table = f"[{fk_schema}].[{fk_table}]"
        full_pk_table = f"[{pk_schema}].[{pk_table}]"
        try:
            consistency_query = f"""
                SELECT COUNT(*) FROM {full_fk_table}
                WHERE [{fk_column}] IS NOT NULL
                  AND [{fk_column}] NOT IN (SELECT [{pk_column}] FROM {full_pk_table})
            """
            mssql_cursor.execute(consistency_query)
            inconsistency_count = mssql_cursor.fetchone()[0]
        except Exception as e:
            print(f"Errore nella verifica della relazione {fk_table}.{fk_column} -> {pk_table}.{pk_column}: {e}")
            inconsistency_count = None

        sqlite_cursor.execute(
            """INSERT INTO relations (source_table_id, source_column, target_table_id, target_column, relation_type, inconsistency_count)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (source_id, fk_column, target_id, pk_column, "foreign_key", inconsistency_count)
        )
        sqlite_conn.commit()

    # Cerca relazioni per assonanza (matching di nomi) per colonne non già in relazione esplicita
    # Per ogni tabella e per ogni colonna, se il nome è simile ad una chiave primaria di un'altra tabella, propone una relazione.
    for (src_schema, src_table), columns in fields_info.items():
        source_id = tables_mapping.get((src_schema, src_table))
        for src_col, src_dtype in columns:
            # Salta se esiste già una relazione esplicita per questo campo
            relation_exists = any(
                (src_schema, src_table, src_col, fk, ft, fc) in explicit_relations
                for (fk, ft, fc, _, _, _) in explicit_relations if fk == src_schema and ft == src_table
            )
            # Per ogni altra tabella, cerca colonne primarie con nome simile
            for (t_schema, t_table), pk_set in primary_keys.items():
                # Evita di mettere in relazione la stessa tabella
                if (t_schema, t_table) == (src_schema, src_table):
                    continue
                target_id = tables_mapping.get((t_schema, t_table))
                for pk_col in pk_set:
                    ratio = difflib.SequenceMatcher(None, src_col.lower(), pk_col.lower()).ratio()
                    if ratio >= SIMILARITY_THRESHOLD:
                        # Se la relazione è già stata registrata (anche in senso inverso) la salto
                        candidate = (src_schema, src_table, src_col, t_schema, t_table, pk_col)
                        if candidate in explicit_relations:
                            continue
                        # Verifica la coerenza: controlla se i valori di src_col esistono in t_table.pk_col
                        full_src_table = f"[{src_schema}].[{src_table}]"
                        full_tgt_table = f"[{t_schema}].[{t_table}]"
                        try:
                            consistency_query = f"""
                                SELECT COUNT(*) FROM {full_src_table}
                                WHERE [{src_col}] IS NOT NULL
                                  AND [{src_col}] NOT IN (SELECT [{pk_col}] FROM {full_tgt_table})
                            """
                            mssql_cursor.execute(consistency_query)
                            inconsistency_count = mssql_cursor.fetchone()[0]
                        except Exception as e:
                            print(f"Errore nella verifica della relazione (assonance) {src_table}.{src_col} -> {t_table}.{pk_col}: {e}")
                            inconsistency_count = None

                        # Inserisce la relazione "assonance" in SQLite
                        sqlite_cursor.execute(
                            """INSERT INTO relations (source_table_id, source_column, target_table_id, target_column, relation_type, inconsistency_count)
                               VALUES (?, ?, ?, ?, ?, ?)""",
                            (source_id, src_col, target_id, pk_col, "assonance", inconsistency_count)
                        )
                        sqlite_conn.commit()

    # Chiusura delle connessioni
    mssql_cursor.close()
    mssql_conn.close()
    sqlite_conn.close()
    print("Analisi completata: dati, statistiche e relazioni salvati in analisi_db.sqlite")

if __name__ == '__main__':
    main()
