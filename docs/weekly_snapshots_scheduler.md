# Weekly Snapshot Scheduler (Windows Task Scheduler)

> **Real snapshot collection is NOT enabled.** `scripts/take_weekly_snapshot.py` currently permits **`practice_test` only** and refuses `practice` and `practice_demo` with no override. Replace `<DBNAME>` only after you intentionally approve enabling a target database.

## Task Settings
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
- **Missed start recovery:** Under the **Settings** tab in Task Scheduler, enable:
  - **Run task as soon as possible after a scheduled start is missed**
  - **If the task fails, restart every:** `10 minutes` (up to 3 times)

## Notes
- The script captures `date.today()` only (no `--as-of` flag) and never overwrites a newer `as_of_date` within the same ISO week.
- Safe to re-run multiple times in the same week; `captured_at` is refreshed on update.
