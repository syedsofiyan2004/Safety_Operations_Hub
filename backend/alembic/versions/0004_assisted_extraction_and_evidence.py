"""Assisted extraction provenance, Safety-receipt evidence, task timing study.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-16
"""
import os
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: Union[str, None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PROTECT_INTAKE = """
    CREATE OR REPLACE FUNCTION soh_protect_intake_evidence() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF OLD.raw_record IS DISTINCT FROM NEW.raw_record
         OR OLD.narrative IS DISTINCT FROM NEW.narrative
         OR OLD.checksum IS DISTINCT FROM NEW.checksum
         OR OLD.source_id IS DISTINCT FROM NEW.source_id
         OR OLD.channel IS DISTINCT FROM NEW.channel
         OR OLD.original_company_received_raw IS DISTINCT FROM NEW.original_company_received_raw
         {extra}
         OR OLD.recovered_from_quarantine_id IS DISTINCT FROM NEW.recovered_from_quarantine_id THEN
        RAISE EXCEPTION 'intake_items source evidence columns are immutable'
          USING ERRCODE = 'integrity_constraint_violation';
      END IF;
      RETURN NEW;
    END $$;
"""


def upgrade() -> None:
    role = os.environ.get("SOH_APP_DB_ROLE", "soh_app")

    op.add_column("intake_items", sa.Column("original_safety_received_raw", sa.String(length=64), nullable=True))
    op.add_column("intake_items", sa.Column("safety_receipt_status", sa.String(length=32), nullable=True))
    op.add_column("intake_items", sa.Column("extraction_claimed_at", sa.DateTime(timezone=True), nullable=True))
    op.execute("UPDATE intake_items SET safety_receipt_status = CASE WHEN safety_received_at IS NULL "
               "THEN 'unknown' ELSE 'source_timestamp' END")
    op.execute(PROTECT_INTAKE.format(
        extra="OR OLD.original_safety_received_raw IS DISTINCT FROM NEW.original_safety_received_raw"))

    op.add_column("extraction_runs", sa.Column("external_status", sa.String(length=32), nullable=True))
    op.add_column("extraction_runs", sa.Column("fallback_used", sa.Boolean(), nullable=False,
                                               server_default=sa.false()))
    op.add_column("extraction_runs", sa.Column("agreement", postgresql.JSONB(), nullable=True))

    op.create_table(
        "task_timings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("intake_item_id", sa.Integer(), sa.ForeignKey("intake_items.id"), nullable=False),
        sa.Column("task_type", sa.String(length=32), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("assignment_basis", sa.String(length=64), nullable=False),
        sa.Column("extraction_run_id", sa.Integer(), sa.ForeignKey("extraction_runs.id"), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("wall_ms", sa.Integer(), nullable=True),
        sa.Column("active_ms", sa.Integer(), nullable=True),
        sa.Column("outcome", sa.String(length=32), nullable=True),
        sa.Column("corrections", postgresql.JSONB(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
    )
    op.create_index("ix_task_timings_user_status", "task_timings", ["user_id", "status"])
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON task_timings TO {role}")
    op.execute(f"GRANT USAGE, SELECT ON SEQUENCE task_timings_id_seq TO {role}")


def downgrade() -> None:
    op.drop_index("ix_task_timings_user_status", table_name="task_timings")
    op.drop_table("task_timings")
    for col in ("agreement", "fallback_used", "external_status"):
        op.drop_column("extraction_runs", col)
    op.execute(PROTECT_INTAKE.format(extra=""))
    for col in ("extraction_claimed_at", "safety_receipt_status", "original_safety_received_raw"):
        op.drop_column("intake_items", col)
