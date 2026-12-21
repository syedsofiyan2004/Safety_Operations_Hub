"""Grant narrowly scoped account-administration writes to the application role.

Revision ID: 0005
Revises: 0004
"""
import os

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    role = os.environ.get("SOH_APP_DB_ROLE", "soh_app")
    op.execute(f"GRANT INSERT ON users TO {role}")
    op.execute(f"GRANT UPDATE (display_name, role, active, password_hash) ON users TO {role}")


def downgrade():
    role = os.environ.get("SOH_APP_DB_ROLE", "soh_app")
    op.execute(f"REVOKE INSERT ON users FROM {role}")
    op.execute(f"REVOKE UPDATE (display_name, role, active, password_hash) ON users FROM {role}")
