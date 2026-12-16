"""Operational workflows: background batch jobs, assignment, quarantine recovery, reliable handoff.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-16
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: Union[str, None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("intake_batches", sa.Column("status", sa.String(length=16), nullable=False,
                                              server_default="completed"))
    op.add_column("intake_batches", sa.Column("source_bytes", sa.LargeBinary(), nullable=True))
    op.add_column("intake_batches", sa.Column("rows_processed", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("intake_batches", sa.Column("started_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("intake_batches", sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("intake_batches", sa.Column("error_code", sa.String(length=64), nullable=True))
    op.add_column("intake_batches", sa.Column("error_detail", sa.Text(), nullable=True))
    op.execute("UPDATE intake_batches SET rows_processed = rows_received")

    for table in ("intake_items", "cases", "intake_quarantine", "alerts"):
        op.add_column(table, sa.Column("assignee_id", sa.Integer(), nullable=True))
        op.create_foreign_key(f"fk_{table}_assignee", table, "users", ["assignee_id"], ["id"])
        op.create_index(f"ix_{table}_assignee", table, ["assignee_id"])
    for table in ("intake_items", "cases", "intake_quarantine"):
        op.add_column(table, sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True))

    op.add_column("intake_items", sa.Column("recovered_from_quarantine_id", sa.Integer(), nullable=True))
    op.create_foreign_key("fk_item_recovered_from", "intake_items", "intake_quarantine",
                          ["recovered_from_quarantine_id"], ["id"])
    op.add_column("intake_quarantine", sa.Column("raw_sha256", sa.String(length=64), nullable=True))
    op.add_column("intake_quarantine", sa.Column("recovered_item_id", sa.Integer(), nullable=True))
    op.create_foreign_key("fk_quarantine_recovered_item", "intake_quarantine", "intake_items",
                          ["recovered_item_id"], ["id"])

    op.add_column("import_attempts", sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("import_attempts", sa.Column("not_before", sa.DateTime(timezone=True), nullable=True))
    op.add_column("import_attempts", sa.Column("auto_retry", sa.Boolean(), nullable=False,
                                               server_default=sa.false()))
    op.add_column("import_attempts", sa.Column("payload_sha256", sa.String(length=64), nullable=True))

    op.create_index("ix_intake_items_batch", "intake_items", ["batch_id"])
    op.create_index("ix_intake_quarantine_status", "intake_quarantine", ["status"])

    op.execute("""
        CREATE OR REPLACE FUNCTION soh_protect_intake_evidence() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF OLD.raw_record IS DISTINCT FROM NEW.raw_record
             OR OLD.narrative IS DISTINCT FROM NEW.narrative
             OR OLD.checksum IS DISTINCT FROM NEW.checksum
             OR OLD.source_id IS DISTINCT FROM NEW.source_id
             OR OLD.channel IS DISTINCT FROM NEW.channel
             OR OLD.original_company_received_raw IS DISTINCT FROM NEW.original_company_received_raw
             OR OLD.recovered_from_quarantine_id IS DISTINCT FROM NEW.recovered_from_quarantine_id THEN
            RAISE EXCEPTION 'intake_items source evidence columns are immutable'
              USING ERRCODE = 'integrity_constraint_violation';
          END IF;
          RETURN NEW;
        END $$;
    """)
    op.execute("""
        CREATE OR REPLACE FUNCTION soh_protect_quarantine_raw() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF OLD.raw_record IS DISTINCT FROM NEW.raw_record
             OR OLD.error_code IS DISTINCT FROM NEW.error_code
             OR OLD.error_detail IS DISTINCT FROM NEW.error_detail
             OR OLD.row_number IS DISTINCT FROM NEW.row_number
             OR OLD.batch_id IS DISTINCT FROM NEW.batch_id
             OR OLD.raw_sha256 IS DISTINCT FROM NEW.raw_sha256 THEN
            RAISE EXCEPTION 'intake_quarantine source evidence columns are immutable'
              USING ERRCODE = 'integrity_constraint_violation';
          END IF;
          RETURN NEW;
        END $$;
    """)
    op.execute("""
        CREATE FUNCTION soh_protect_batch_source() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF OLD.file_sha256 IS DISTINCT FROM NEW.file_sha256
             OR OLD.filename IS DISTINCT FROM NEW.filename
             OR OLD.adapter IS DISTINCT FROM NEW.adapter
             OR (OLD.source_bytes IS NOT NULL AND OLD.source_bytes IS DISTINCT FROM NEW.source_bytes) THEN
            RAISE EXCEPTION 'intake_batches source file columns are immutable'
              USING ERRCODE = 'integrity_constraint_violation';
          END IF;
          RETURN NEW;
        END $$;
    """)
    op.execute("""
        CREATE TRIGGER intake_batches_protect_source
        BEFORE UPDATE ON intake_batches
        FOR EACH ROW EXECUTE FUNCTION soh_protect_batch_source();
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS intake_batches_protect_source ON intake_batches")
    op.execute("DROP FUNCTION IF EXISTS soh_protect_batch_source()")
    op.drop_index("ix_intake_quarantine_status", table_name="intake_quarantine")
    op.drop_index("ix_intake_items_batch", table_name="intake_items")
    for col in ("payload_sha256", "auto_retry", "not_before", "sent_at"):
        op.drop_column("import_attempts", col)
    op.drop_constraint("fk_quarantine_recovered_item", "intake_quarantine", type_="foreignkey")
    op.drop_column("intake_quarantine", "recovered_item_id")
    op.drop_column("intake_quarantine", "raw_sha256")
    op.drop_constraint("fk_item_recovered_from", "intake_items", type_="foreignkey")
    op.drop_column("intake_items", "recovered_from_quarantine_id")
    for table in ("intake_items", "cases", "intake_quarantine"):
        op.drop_column(table, "assigned_at")
    for table in ("intake_items", "cases", "intake_quarantine", "alerts"):
        op.drop_index(f"ix_{table}_assignee", table_name=table)
        op.drop_constraint(f"fk_{table}_assignee", table, type_="foreignkey")
        op.drop_column(table, "assignee_id")
    for col in ("error_detail", "error_code", "completed_at", "started_at", "rows_processed", "source_bytes", "status"):
        op.drop_column("intake_batches", col)
