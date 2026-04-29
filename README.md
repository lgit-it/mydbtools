# mydbtools

Tools di esplorazione di database.

## Export schema MSSQL

Script: `mssql_schema_export.py`

Funzionalità:
- Connessione a Microsoft SQL Server via ODBC (`pyodbc`).
- Estrazione di tutte le tabelle utente con:
  - campi,
  - tipi,
  - nullabilità,
  - default,
  - descrizioni (`MS_Description`),
  - chiavi primarie,
  - indici,
  - chiavi esterne.
- Generazione di:
  - file Markdown tabellare,
  - grafo Mermaid ER con relazioni.

### Installazione dipendenza

```bash
pip install pyodbc
```

### Esempio utilizzo

```bash
python mssql_schema_export.py \
  --server localhost \
  --database MyDatabase \
  --username sa \
  --password 'YourStrong!Passw0rd' \
  --output-md schema.md \
  --output-mermaid schema.mmd
```

Per autenticazione integrata Windows:

```bash
python mssql_schema_export.py \
  --server localhost \
  --database MyDatabase \
  --trusted-connection
```

Per limitare l'export ad alcuni schemi:

```bash
python mssql_schema_export.py \
  --server localhost \
  --database MyDatabase \
  --trusted-connection \
  --schemas dbo sales
```
