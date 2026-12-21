"""Operational commands: bootstrap (migrate + seed), import-file."""
import argparse
import os
import secrets
import sys
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

DEMO_USERS = [
    ("proc.anna", "Anna Keller", "processor"),
    ("proc.ben", "Ben Moreau", "processor"),
    ("med.rhea", "Dr. Rhea Patel", "medical_reviewer"),
    ("sup.lena", "Lena Costa", "supervisor"),
    ("sup.marco", "Marco Rossi", "supervisor"),
    ("admin.omar", "Dr. Lukas Brenner", "admin"),
    ("audit.ida", "Ida Svensson", "auditor"),
]


def migrate(owner_url: str) -> None:
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(Path(__file__).resolve().parent.parent / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", owner_url)
    command.upgrade(cfg, "head")


def seed(owner_url: str, credentials_path: str | None) -> list[tuple[str, str, str]]:
    from . import config_control
    from .clock import utcnow
    from .config import get_settings
    from .models import User
    from .security import hash_password

    created = []
    engine = create_engine(owner_url)
    with Session(engine) as db:
        if db.execute(select(User.id).limit(1)).first() is None:
            for username, name, role in DEMO_USERS:
                username = ("admin.lukas" if username == "admin.omar" else username) + "@pharmacovigilance.com"
                pw = secrets.token_urlsafe(12)
                db.add(User(username=username, display_name=name, role=role, password_hash=hash_password(pw),
                            active=True, failed_attempts=0, created_at=utcnow()))
                created.append((username, role, pw))
        s = get_settings()
        config_control.seed(db, s.llm_model, s.llm_provider, s.llm_base_url)
        db.commit()
    if created and credentials_path:
        p = Path(credentials_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        lines = ["# Synthetic demo accounts generated locally at first start. Do not commit.",
                 "# username\trole\tpassword"] + [f"{u}\t{r}\t{pw}" for u, r, pw in created]
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass
    return created


def import_file(path: str, adapter: str, username: str) -> None:
    from .db import get_sessionmaker
    from .intake.service import import_batch
    from .models import User

    with get_sessionmaker()() as db:
        user = db.execute(select(User).where(User.username == username)).scalar_one()
        batch = import_batch(db, user, Path(path).name, adapter, Path(path).read_bytes())
        db.commit()
        print(f"{batch.batch_ref}: rows={batch.rows_received} accepted={batch.accepted} "
              f"repeats={batch.exact_repeats} quarantined={batch.quarantined} reconciled={batch.reconciled}")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="soh")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("bootstrap")
    imp = sub.add_parser("import-file")
    imp.add_argument("path")
    imp.add_argument("adapter")
    imp.add_argument("--as", dest="username", default="proc.anna")
    args = p.parse_args(argv)
    if args.cmd == "bootstrap":
        from .config import get_settings

        s = get_settings()
        if not s.owner_database_url:
            print("SOH_OWNER_DATABASE_URL is required for bootstrap", file=sys.stderr)
            return 2
        migrate(s.owner_database_url)
        created = seed(s.owner_database_url, s.demo_credentials_path)
        print(f"bootstrap complete; demo accounts created: {len(created)}"
              + (f" (credentials written to {s.demo_credentials_path})" if created else ""))
    elif args.cmd == "import-file":
        import_file(args.path, args.adapter, args.username)
    return 0


if __name__ == "__main__":
    sys.exit(main())
