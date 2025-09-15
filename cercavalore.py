#!/usr/bin/env python3
import os
import sys
import pyodbc
from inputimeout import inputimeout, TimeoutOccurred

def display_results_paginated(cursor, total_rows, column_names):
    """
    Visualizza i risultati in modo paginato, chiedendo all'utente come procedere.
    """
    offset = 0
    displayed_rows=1  # Numero di righe da visualizzare per pagina
    print(f"\nVisualizzazione dei risultati: {total_rows} righe totali.")
    while offset < total_rows:
        rows_to_fetch = min(displayed_rows, total_rows - offset)
        # Il metodo fetchmany non è standard in pyodbc per muoversi su un cursore già eseguito.
        # È più affidabile recuperare tutti i risultati e gestire la paginazione in Python.
        # Per semplicità e performance, qui recuperiamo le righe in batch.
        # Nota: La query viene rieseguita per ogni batch, il che non è ideale per tabelle molto grandi.
        # Un approccio migliore con SQL Server > 2012 sarebbe usare OFFSET/FETCH.
        
        # Questa parte è stata semplificata per recuperare tutti i risultati e paginarli in memoria
        # per evitare di rieseguire la query.
        
        # Stampa le righe per la pagina corrente
        current_rows = cursor.fetchmany(displayed_rows)
        if not current_rows:
            break # Esce se non ci sono più righe da leggere

        for row in current_rows:
            print("Record:", row)
        
        offset += len(current_rows)

        if offset < total_rows:
            try:
                prompt = (
                    f"Visualizzate {offset} di {total_rows} righe. "
                    "Vuoi continuare? (Sì/No/Tutte) [Default: No in 10s]: "
                )
                choice = inputimeout(prompt=prompt, timeout=10).lower()
            except TimeoutOccurred:
                choice = "no" # Default se l'utente non risponde
            
            if choice in ["s", "si", "sì"]:
                continue
            elif choice in ["t", "tutte"]:
                remaining_rows = cursor.fetchall()
                for row in remaining_rows:
                    print("Record:", row)
                break # Esce dopo aver mostrato tutto
            else: # "no", "n" o qualsiasi altra cosa
                print("Visualizzazione interrotta.")
                break
        displayed_rows=10


def search_in_database(db_name, conn_str_template):
    """
    Esegue la ricerca della stringa in uno specifico database.
    """
    found_in_db = False
    conn_str = conn_str_template.format(database=db_name)
    
    try:
        mssql_conn = pyodbc.connect(conn_str)
        mssql_cursor = mssql_conn.cursor()
    except Exception as e:
        print(f"\nErrore di connessione al database {db_name}: {e}")
        return False

    print(f"\n--- Inizio ricerca nel database: {db_name} ---")
    
    try:
        # Recupera l'elenco delle tabelle (BASE TABLE) dal catalogo INFORMATION_SCHEMA
        mssql_cursor.execute("""
            SELECT TABLE_SCHEMA, TABLE_NAME 
            FROM INFORMATION_SCHEMA.TABLES 
            WHERE TABLE_TYPE='BASE TABLE'
        """)
        tables = mssql_cursor.fetchall()

        # Per ciascuna tabella, individua le colonne testuali e verifica la presenza della stringa
        for table_schema, table_name in tables:
            full_table_name = f"[{db_name}].[{table_schema}].[{table_name}]"

            # Recupera le colonne testuali della tabella
            mssql_cursor.execute("""
                SELECT COLUMN_NAME, LOWER(DATA_TYPE) AS data_type
                FROM INFORMATION_SCHEMA.COLUMNS 
                WHERE TABLE_SCHEMA = ? AND TABLE_NAME = ?
                  AND LOWER(DATA_TYPE) IN ('char', 'varchar', 'text', 'nchar', 'nvarchar', 'ntext')
            """, (table_schema, table_name))
            columns = mssql_cursor.fetchall()

            if not columns:
                continue

            # Costruisce la clausola WHERE
            conditions = [f"[{col.COLUMN_NAME}] LIKE ?" for col in columns]
            params = [f"%{search_value}%"] * len(columns)
            where_clause = " OR ".join(conditions)
            
            query_count = f"SELECT COUNT(*) FROM {full_table_name} WHERE {where_clause}"
            
            try:
                mssql_cursor.execute(query_count, params)
                total_count = mssql_cursor.fetchone()[0]
            except Exception as e:
                print(f"Errore nel contare le righe della tabella {full_table_name}: {e}")
                continue

            if total_count > 0:
                found_in_db = True
                print(f"\nTrovato nella tabella {full_table_name}: {total_count} occorrenza/e.")
                
                query_records = f"SELECT * FROM {full_table_name} WHERE {where_clause}"
                try:
                    mssql_cursor.execute(query_records, params)
                    column_names = [column[0] for column in mssql_cursor.description]
                    print("Colonne:", column_names)
                    
                    # Usa la funzione di paginazione per visualizzare i risultati
                    # Passiamo una nuova esecuzione del cursore per la paginazione
                    #####paginated_cursor = mssql_conn.cursor()
                    mssql_cursor.execute(query_records, params)
                    display_results_paginated(mssql_cursor, total_count, column_names)
                    #####mssql_cursor.close()

                except Exception as e:
                    print(f"Errore nel recuperare i record dalla tabella {full_table_name}: {e}")

    finally:
        mssql_cursor.close()
        mssql_conn.close()
        print(f"--- Fine ricerca nel database: {db_name} ---")

    return found_in_db

def main():
    # Parametri di connessione a MS SQL
    mssql_server = os.getenv("MSSQL_SERVER")
    mssql_port = os.getenv("MSSQL_PORT", "1433")
    mssql_user = os.getenv("MSSQL_USER")
    mssql_password = os.getenv("MSSQL_PASSWORD")
    
    # Costruisce la lista dei database da controllare
    databases_to_check = []
    if os.getenv("MSSQL_DB"):
        databases_to_check.append(os.getenv("MSSQL_DB"))
    if os.getenv("MSSQL_DB1"):
        databases_to_check.append(os.getenv("MSSQL_DB1"))
    if os.getenv("MSSQL_DB2"):
        databases_to_check.append(os.getenv("MSSQL_DB2"))

    if not all([mssql_server, mssql_user, mssql_password]) or not databases_to_check:
        print("Errore: Parametri di connessione (SERVER, USER, PASSWORD) o database non definiti.")
        print("Assicurarsi che almeno MSSQL_DB sia impostata.")
        sys.exit(1)

    # Modello della stringa di connessione
    if (mssql_user.lower() == "integrated_user"):
        conn_str_template = (
            f"DRIVER=ODBC Driver 18 for SQL Server;TrustServerCertificate=yes;"
            f"SERVER={mssql_server},{mssql_port};"
            f"DATABASE={{database}};"  # Il nome del DB sarà inserito dinamicamente
            "Authentication=ActiveDirectoryIntegrated"
        )
    else:
        conn_str_template = (
            f"DRIVER=ODBC Driver 18 for SQL Server;TrustServerCertificate=yes;"
            f"SERVER={mssql_server},{mssql_port};"
            f"DATABASE={{database}};"  # Il nome del DB sarà inserito dinamicamente
            f"UID={mssql_user};"
            f"PWD={mssql_password}"
        )

    global search_value # Rende la variabile globale per l'accesso in search_in_database

    while True:
        # Richiesta della stringa da cercare all'utente
        search_input = input("\nInserisci la stringa da cercare (o '\\q' per uscire): ").strip()
        
        if search_input.lower() == '\\q':
            print("Uscita richiesta.")
            break
        
        if not search_input:
            print("Nessuna stringa inserita. Riprova.")
            continue

        search_value = search_input
        found_anything_overall = False

        for db in databases_to_check:
            if search_in_database(db, conn_str_template):
                found_anything_overall = True
        
        if not found_anything_overall:
            print(f"\nLa stringa '{search_value}' non è stata trovata in nessun database configurato.")

if __name__ == '__main__':
    main()