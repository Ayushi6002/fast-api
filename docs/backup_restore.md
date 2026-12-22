# Backup & Restore Runbook

## Prerequisites
- PostgreSQL client tools (`pg_dump`, `pg_restore`, `createdb`, `dropdb`). On Windows with PostgreSQL 19, they are under `C:\Program Files\PostgreSQL\19\bin`.
- A `pgpass` file (never pass passwords on the CLI or commit them):
  - Windows default: `%APPDATA%\postgresql\pgpass.conf`
  - Or set `PGPASSFILE` to a protected path outside the repository.
  - Format: `127.0.0.1:5432:*:postgres:<password>`

## Create a Backup
```powershell
python scripts/backup_db.py --dbname practice_demo --out-dir D:\db_backups
```
- Uses `pg_dump --format=custom --no-password` with credentials strictly from `pgpass`.
- Refuses any `--out-dir` inside the repository.
- Keeps the last **7** `<dbname>_*.dump` files and removes older ones after a successful non-empty dump.

## Restore Into a New Scratch Database
1. Create an empty scratch database:
   ```powershell
   & "C:\Program Files\PostgreSQL\19\bin\createdb.exe" -w -h 127.0.0.1 -p 5432 -U postgres practice_restore_scratch
   ```
2. Restore the dump file:
   ```powershell
   & "C:\Program Files\PostgreSQL\19\bin\pg_restore.exe" -w -h 127.0.0.1 -p 5432 -U postgres -d practice_restore_scratch --clean --if-exists --no-owner D:\db_backups\<file>.dump
   ```
3. Verify row counts / migrations:
   ```powershell
   & "C:\Program Files\PostgreSQL\19\bin\psql.exe" -w -h 127.0.0.1 -p 5432 -U postgres -d practice_restore_scratch -c "SELECT version FROM schema_migrations ORDER BY 1;"
   ```
4. Drop the scratch database when done:
   ```powershell
   & "C:\Program Files\PostgreSQL\19\bin\dropdb.exe" -w -h 127.0.0.1 -p 5432 -U postgres practice_restore_scratch
   ```
