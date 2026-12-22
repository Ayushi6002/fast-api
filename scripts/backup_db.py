"""Create timestamped PostgreSQL backups using pg_dump and pgpass credentials only.

Never accepts passwords on the command line or prints credentials.
Default backup directory is outside the repository (D:\\db_backups).
Retains the last 7 backups per database.
"""
import argparse
from datetime import datetime, timezone
import glob
import os
from pathlib import Path
import shutil
import subprocess

KEEP_LAST = 7
DEFAULT_BACKUP_DIR = Path(r"D:\db_backups")
REPO_ROOT = Path(__file__).resolve().parents[1]


def find_pg_dump() -> str:
    env_path = os.getenv("PG_DUMP_PATH")
    if env_path and Path(env_path).is_file():
        return env_path
    on_path = shutil.which("pg_dump")
    if on_path:
        return on_path
    candidates = sorted(glob.glob(r"C:\Program Files\PostgreSQL\*\bin\pg_dump.exe"), reverse=True)
    if candidates:
        return candidates[0]
    raise FileNotFoundError("pg_dump not found; set PG_DUMP_PATH or add PostgreSQL bin/ to PATH.")


def validate_out_dir(out_dir: Path) -> Path:
    resolved = out_dir.resolve()
    repo_resolved = REPO_ROOT.resolve()
    try:
        resolved.relative_to(repo_resolved)
        raise ValueError(f"Backup directory must be outside the repository ({repo_resolved}).")
    except ValueError as exc:
        if "outside the repository" in str(exc):
            raise
    return resolved


def rotate_backups(out_dir: Path, dbname: str, keep: int = KEEP_LAST) -> list[Path]:
    """Keep the newest `keep` backups matching `<dbname>_*.dump`; return deleted paths."""
    matches = sorted(
        out_dir.glob(f"{dbname}_*.dump"),
        key=lambda p: (p.name, p.stat().st_mtime),
        reverse=True,
    )
    removed: list[Path] = []
    for old in matches[keep:]:
        old.unlink()
        removed.append(old)
    return removed


def run_backup(
    dbname: str,
    host: str,
    port: int,
    user: str,
    out_dir: Path,
    pgpass_file: str | None = None,
    keep: int = KEEP_LAST,
) -> Path:
    safe_dir = validate_out_dir(out_dir)
    safe_dir.mkdir(parents=True, exist_ok=True)
    pg_dump = find_pg_dump()

    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    out_file = safe_dir / f"{dbname}_{ts}.dump"

    env = os.environ.copy()
    # Strictly prohibit passing password via PGPASSWORD; require pgpass.
    env.pop("PGPASSWORD", None)
    if pgpass_file:
        env["PGPASSFILE"] = pgpass_file

    cmd = [
        pg_dump,
        "--format=custom",
        "--no-password",
        f"--host={host}",
        f"--port={port}",
        f"--username={user}",
        f"--dbname={dbname}",
        f"--file={out_file}",
    ]
    res = subprocess.run(cmd, env=env, capture_output=True, text=True)
    if res.returncode != 0:
        if out_file.exists():
            out_file.unlink()
        raise RuntimeError(f"pg_dump failed (exit {res.returncode}): {res.stderr.strip()}")
    if not out_file.exists() or out_file.stat().st_size == 0:
        raise RuntimeError("pg_dump produced an empty backup file.")

    rotate_backups(safe_dir, dbname, keep=keep)
    return out_file


def main() -> None:
    parser = argparse.ArgumentParser(description="Back up a PostgreSQL database using pgpass.")
    parser.add_argument("--dbname", required=True)
    parser.add_argument("--host", default=os.getenv("DB_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("DB_PORT", "5432")))
    parser.add_argument("--user", default=os.getenv("DB_USER", "postgres"))
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_BACKUP_DIR)
    parser.add_argument("--pgpass", default=os.getenv("PGPASSFILE"))
    parser.add_argument("--keep", type=int, default=KEEP_LAST)
    args = parser.parse_args()

    out_file = run_backup(
        dbname=args.dbname,
        host=args.host,
        port=args.port,
        user=args.user,
        out_dir=args.out_dir,
        pgpass_file=args.pgpass,
        keep=args.keep,
    )
    print(f"OK: backup saved to {out_file} ({out_file.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
