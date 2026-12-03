"""camera city

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-03 03:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('cameras', schema=None) as batch_op:
        batch_op.add_column(sa.Column('city', sa.String(length=64), nullable=False, server_default=''))


def downgrade() -> None:
    # Нативное удаление столбца (SQLite ≥ 3.35): без пересоздания таблицы, на которую ссылаются внешние ключи
    op.execute('ALTER TABLE cameras DROP COLUMN city')
