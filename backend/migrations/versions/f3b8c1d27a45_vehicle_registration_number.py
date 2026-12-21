"""vehicles.registration_no: the number plate an owner adds their car by

Revision ID: f3b8c1d27a45
Revises: e7a1b94c2d10
Create Date: 2026-12-21
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f3b8c1d27a45"
down_revision: Union[str, None] = "e7a1b94c2d10"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("vehicles", sa.Column("registration_no", sa.String(length=16), nullable=True))
    op.create_index("ix_vehicles_registration_no", "vehicles", ["registration_no"])


def downgrade() -> None:
    op.drop_index("ix_vehicles_registration_no", table_name="vehicles")
    op.drop_column("vehicles", "registration_no")
