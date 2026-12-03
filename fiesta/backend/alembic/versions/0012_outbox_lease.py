"""Outbox leases: an event is claimed in its own short transaction
(`locked_until`, `claimed_by`) and processed with no transaction held; a failed
one waits `next_attempt_at` (exponential backoff) before it is due again.

Before this, one transaction lasted the whole reindex: a 46-minute MagIC
reindex outlived the proxies' 30-minute idle cut, its commit failed, and the
attempt count rolled back with it (dev, 2026-12).

add_column renders its schema literally: the resolved node schema is used,
never a token.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-02
"""

import sqlalchemy as sa

from alembic import context, op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

COLUMNS = {
    "locked_until": sa.DateTime(timezone=True),
    "next_attempt_at": sa.DateTime(timezone=True),
    "claimed_by": sa.String(128),
}


def upgrade() -> None:
    schema = context.config.attributes["node_schema"]
    inspector = sa.inspect(op.get_bind())
    columns = {c["name"] for c in inspector.get_columns("outbox", schema=schema)}
    for name, type_ in COLUMNS.items():
        if name not in columns:
            op.add_column("outbox", sa.Column(name, type_), schema=schema)
    indexes = {i["name"] for i in inspector.get_indexes("outbox", schema=schema)}
    if "ix_outbox_pending" not in indexes:
        # The claim's scan: incomplete events, oldest first.
        op.create_index(
            "ix_outbox_pending",
            "outbox",
            ["id"],
            schema=schema,
            postgresql_where=sa.text("completed_at IS NULL"),
        )


def downgrade() -> None:
    schema = context.config.attributes["node_schema"]
    op.drop_index("ix_outbox_pending", table_name="outbox", schema=schema)
    for name in COLUMNS:
        op.drop_column("outbox", name, schema=schema)
