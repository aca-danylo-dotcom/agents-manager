"""обращение = разговор: колонки messages и goals в daily_stats

Revision ID: 0003_sessions
Revises: 0002_rollup
Create Date: 2026-07-27
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0003_sessions"
down_revision: Union[str, None] = "0002_rollup"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # `ops` меняет смысл: было «сколько сообщений обработал бот», стало «сколько
    # разговоров». Сообщения переезжают в свою колонку — по ним считается средняя
    # скорость ответа, делить сумму времён на разговоры нельзя (в разговоре их
    # несколько, да ещё и паузы между репликами клиента).
    with op.batch_alter_table("daily_stats", schema=None) as batch_op:
        batch_op.add_column(sa.Column("messages", sa.Integer(), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("goals", sa.JSON(), nullable=False, server_default="{}"))

    # старое ops и было числом сообщений — переносим как есть
    op.execute("UPDATE daily_stats SET messages = ops")

    # А вот сам ops после этого завышен: старые сутки посчитаны по сообщениям.
    # Пересчитать его миграцией нельзя — склейка в разговоры идёт по сырым
    # событиям и знает про местные сутки и SESSION_GAP_MIN. Поэтому после
    # обновления нужен пересчёт: python scripts/rollup.py (см. README).


def downgrade() -> None:
    with op.batch_alter_table("daily_stats", schema=None) as batch_op:
        batch_op.drop_column("goals")
        batch_op.drop_column("messages")
