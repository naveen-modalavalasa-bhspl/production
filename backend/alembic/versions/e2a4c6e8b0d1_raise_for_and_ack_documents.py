"""Indents raised FOR a reporting position, and acknowledgements as approved documents
(2026-12-08).

`ind_indents` gains who an indent was raised for (position + holder snapshot) and the
raiser's own hat. `ind_acknowledgements` / `ind_acknowledgement_items` carry a receipt
through its INDENT_ACKNOWLEDGEMENT ladder before it is applied. Idempotent.

Revision ID: e2a4c6e8b0d1
Revises: da110162fdb7
Create Date: 2026-12-08
"""
import sqlalchemy as sa
from alembic import op

revision = "e2a4c6e8b0d1"
down_revision = "da110162fdb7"
branch_labels = None
depends_on = None

_INDENT_COLUMNS = (
    ("raised_for_position_id", sa.BigInteger, True),
    ("raised_for_position_name", lambda: sa.String(200), False),
    ("raised_for_employee_id", sa.BigInteger, True),
    ("raised_for_employee_name", lambda: sa.String(200), False),
    ("raised_by_position_id", sa.BigInteger, True),
    ("raised_by_position_name", lambda: sa.String(200), False),
)


def _inspector():
    return sa.inspect(op.get_bind())


def _cols(table: str) -> set[str]:
    return {c["name"] for c in _inspector().get_columns(table)}


def upgrade() -> None:
    have = _cols("ind_indents")
    for name, kind, indexed in _INDENT_COLUMNS:
        if name in have:
            continue
        op.add_column("ind_indents", sa.Column(name, kind(), nullable=True))
        if indexed:
            op.create_index(f"ix_ind_indents_{name}", "ind_indents", [name])

    if not _inspector().has_table("ind_acknowledgements"):
        op.create_table(
            "ind_acknowledgements",
            sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column("ack_no", sa.String(50), nullable=False, unique=True),
            sa.Column("indent_id", sa.BigInteger(),
                      sa.ForeignKey("ind_indents.id", ondelete="CASCADE"), nullable=False),
            sa.Column("indent_no", sa.String(50), nullable=True),
            sa.Column("status", sa.String(30), nullable=False),
            sa.Column("condition", sa.String(20), nullable=True),
            sa.Column("remarks", sa.Text(), nullable=True),
            sa.Column("total_lines", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("accepted_qty", sa.Numeric(16, 3), nullable=False, server_default="0"),
            sa.Column("rejected_qty", sa.Numeric(16, 3), nullable=False, server_default="0"),
            sa.Column("submitted_by_id", sa.BigInteger(), nullable=True),
            sa.Column("submitted_by_name", sa.String(200), nullable=True),
            sa.Column("submitted_position_id", sa.BigInteger(), nullable=True),
            sa.Column("submitted_position_name", sa.String(200), nullable=True),
            sa.Column("project_id", sa.BigInteger(), nullable=True),
            sa.Column("project_name", sa.String(200), nullable=True),
            sa.Column("current_stage_name", sa.String(200), nullable=True),
            sa.Column("current_approver_name", sa.String(200), nullable=True),
            sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("decided_by_name", sa.String(200), nullable=True),
            sa.Column("decision_comments", sa.String(500), nullable=True),
            sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("confirmed_by_name", sa.String(200), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                      server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False,
                      server_default=sa.func.now()),
        )
        for col in ("indent_id", "status", "submitted_by_id", "submitted_position_id",
                    "project_id"):
            op.create_index(f"ix_ind_acknowledgements_{col}", "ind_acknowledgements", [col])
        op.create_index("ix_ind_ack_indent_status", "ind_acknowledgements",
                        ["indent_id", "status"])

    if not _inspector().has_table("ind_acknowledgement_items"):
        op.create_table(
            "ind_acknowledgement_items",
            sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column("acknowledgement_id", sa.BigInteger(),
                      sa.ForeignKey("ind_acknowledgements.id", ondelete="CASCADE"),
                      nullable=False),
            sa.Column("indent_item_id", sa.BigInteger(), nullable=False),
            sa.Column("item_code", sa.String(50), nullable=True),
            sa.Column("item_name", sa.String(300), nullable=True),
            sa.Column("uom_code", sa.String(20), nullable=True),
            sa.Column("received_qty", sa.Numeric(16, 3), nullable=False, server_default="0"),
            sa.Column("rejected_qty", sa.Numeric(16, 3), nullable=False, server_default="0"),
            sa.Column("rejections", sa.JSON(), nullable=True),
            sa.Column("package_receipts", sa.JSON(), nullable=True),
        )
        op.create_index("ix_ind_acknowledgement_items_acknowledgement_id",
                        "ind_acknowledgement_items", ["acknowledgement_id"])
        op.create_index("ix_ind_acknowledgement_items_indent_item_id",
                        "ind_acknowledgement_items", ["indent_item_id"])


def downgrade() -> None:
    for table in ("ind_acknowledgement_items", "ind_acknowledgements"):
        if _inspector().has_table(table):
            op.drop_table(table)
    have = _cols("ind_indents")
    for name, _kind, indexed in reversed(_INDENT_COLUMNS):
        if name not in have:
            continue
        if indexed:
            op.drop_index(f"ix_ind_indents_{name}", table_name="ind_indents")
        op.drop_column("ind_indents", name)
