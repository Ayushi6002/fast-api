# Weekly Snapshot Scheduler (Windows Task Scheduler)

> **Real snapshot collection is NOT enabled.** `scripts/take_weekly_snapshot.py` fails closed unless `SNAPSHOT_ALLOWED_DB` is set in `D:\fast api\.env` and matches `--dbname` verbatim. **`practice` is always blocked with no override.**

## Pre-Enable Steps (Run Manually on `<DBNAME>`, e.g. `practice_demo`)

1. **Take a pre-migration backup (outside repo):**
   ```powershell
   .\venv\Scripts\python.exe scripts\backup_db.py --dbname <DBNAME> --out-dir D:\db_backups
   ```
2. **Apply migration `003` using the database owner account:**
   Prompt securely in PowerShell (do not write passwords in any file or command history), then clear the env vars and close that PowerShell window:
   ```powershell
   $env:DB_USER = "postgres"
   $sec = Read-Host "Owner DB password" -AsSecureString
   $env:DB_PASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
   .\venv\Scripts\python.exe scripts\migrate.py --dbname <DBNAME> --confirm-db <DBNAME> --direction up
   Remove-Item Env:DB_PASSWORD
   Remove-Item Env:DB_USER
   # Close this PowerShell window when finished.
   ```
3. **Configure persistent allow-list in `D:\fast api\.env`:**
   Add:
   ```text
   SNAPSHOT_ALLOWED_DB=<DBNAME>
   ```
   `scripts/take_weekly_snapshot.py` loads `D:\fast api\.env` automatically via `load_dotenv(REPO_ROOT / ".env")`, so the setting persists for Task Scheduler.
4. **Manual first run (captures today only):**
   ```powershell
   .\venv\Scripts\python.exe scripts\take_weekly_snapshot.py --dbname <DBNAME>
   ```
   Verify exit code `0` and row count equals project count.

## Windows Task Scheduler Settings
- **Trigger:** Weekly, every Monday at `09:00` local time.
- **Program/script:** `D:\fast api\venv\Scripts\python.exe`
- **Add arguments:**
  ```text
  scripts\take_weekly_snapshot.py --dbname <DBNAME>
  ```
- **Start in (working directory):** `D:\fast api`
- **Log file (optional wrapper via `cmd.exe`):**
  ```text
  cmd.exe /c ""D:\fast api\venv\Scripts\python.exe" "D:\fast api\scripts\take_weekly_snapshot.py" --dbname <DBNAME> >> "D:\db_backups\weekly_snapshot.log" 2>&1"
  ```
- **Exit code:** Returns `0` on success and non-zero (`1`+) on refused database or error, so Task Scheduler records failures cleanly.
- **Missed start recovery:** Under the **Settings** tab, enable:
  - **Run task as soon as possible after a scheduled start is missed**
  - **If the task fails, restart every:** `10 minutes` (up to 3 times)

## Rollback
1. Disable or delete the Windows Task Scheduler task.
2. Remove or clear `SNAPSHOT_ALLOWED_DB` in `D:\fast api\.env` (script immediately fails closed).
3. **Take a NEW backup *before* running `003` DOWN** (do not restore the pre-migration dump to recover snapshots):
   ```powershell
   .\venv\Scripts\python.exe scripts\backup_db.py --dbname <DBNAME> --out-dir D:\db_backups
   $env:DB_USER = "postgres"
   $sec = Read-Host "Owner DB password" -AsSecureString
   $env:DB_PASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
   .\venv\Scripts\python.exe scripts\migrate.py --dbname <DBNAME> --confirm-db <DBNAME> --direction down --target 003
   Remove-Item Env:DB_PASSWORD
   Remove-Item Env:DB_USER
   # Close this PowerShell window when finished.
   ```
   > **Warning:** `003` DOWN drops `project_weekly_snapshots` and permanently deletes all stored snapshot history from the live database.
