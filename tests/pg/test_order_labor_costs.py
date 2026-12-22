from datetime import datetime
from uuid import uuid4

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from controllers.order_labor_costs import validate_labor_costs_rows
from sql_builders.orders import labor_costs
from tests.pg.conftest import run_generated_sql
from tests.test_order_labor_costs_validation import make_row


@pytest.mark.parametrize("mixed", [False, True])
async def test_labor_costs(pg_session: AsyncSession, mixed: bool) -> None:
    number = "PG" + uuid4().hex[:9]
    order_id = await pg_session.scalar(
        text("""
        WITH initial AS (
            INSERT INTO public.orders_status (order_number,id_orders_status_types,date_status)
            SELECT :n,id,LOCALTIMESTAMP FROM public.orders_status_types WHERE status='WAPPR' RETURNING id
        )
        INSERT INTO public.orders (order_number,id_orders_status)
        SELECT :n,id FROM initial RETURNING id
    """),
        {"n": number},
    )
    assert order_id
    rows = [make_row(number)]
    if mixed:
        rows.extend(
            [
                make_row(
                    number,
                    **{
                        "Тип сотрудника": "Работник",
                        "Дата начала": "06.10.2026",
                        "Дата окончания": "06.10.2026",
                        "Время окончания": "02:00",
                        "Время": "2:00",
                        "Перерыв в выполнении": "0:15",
                        "Задача": 2,
                    },
                ),
                make_row(
                    number,
                    **{
                        "Тип сотрудника": "Ученик",
                        "Дата начала": "01.12.2026",
                        "Время окончания": "01:00",
                        "Время": "1:00",
                        "Перерыв в выполнении": "0:05",
                    },
                ),
            ]
        )
    errors, valid = await validate_labor_costs_rows(pg_session, rows)
    assert not errors
    user = await pg_session.scalar(text("SELECT min(id) FROM public.fdw_users"))
    assert user is not None
    await run_generated_sql(pg_session, "\n".join(labor_costs(valid, user)))
    result = (
        await pg_session.execute(
            text("""
        SELECT r.factual_start,r.factual_end,r.duration,r.hours_worker,r.hours_student,r.hours_all,
               r.summary_duration,r.downtime_total_time,t.status,s.id_user_change,s.date_status=LOCALTIMESTAMP,s.order_number
        FROM public.orders o JOIN public.labor_results r ON r.id=o.id_labor_results
        JOIN public.orders_status s ON s.id=o.id_orders_status
        JOIN public.orders_status_types t ON t.id=s.id_orders_status_types WHERE o.id=:id
    """),
            {"id": order_id},
        )
    ).one()
    start, end = datetime(2026, 10, 6, 21), datetime(2026, 11, 30, 21)
    assert result[8:] == ("WODONE", user, True, number)
    if mixed:
        assert result[:8] == (datetime(2026, 10, 5, 21), datetime(2026, 11, 30, 22), 80700, 120, 79260, 79380, 0, 20)
    else:
        assert result[:8] == (start, end, 79200, 0, 79200, 79200, 0, None)
    entries = (
        await pg_session.execute(
            text("""
        SELECT c.task,c.start_time,c.end_time,c.total_time,c.is_worker,c.worker_type,c.id_order,
               u.firstname || ' ' || u.lastname
        FROM public.orders_to_labor_costs l JOIN public.labor_costs c ON c.id=l.id_labor_costs
        JOIN public.fdw_users u ON u.id=c.id_person WHERE l.id_order=:id ORDER BY c.id
    """),
            {"id": order_id},
        )
    ).all()
    expected = [(0, start, end, 79200, False, "CONTRACTOR", None, '. ООО "ЕПК Бренко"')]

    if mixed:
        expected.extend(
            [
                (
                    2,
                    datetime(2026, 10, 5, 21),
                    datetime(2026, 10, 5, 23),
                    120,
                    True,
                    "WORKER",
                    None,
                    '. ООО "ЕПК Бренко"',
                ),
                (0, end, datetime(2026, 11, 30, 22), 60, False, "STUDENT", None, '. ООО "ЕПК Бренко"'),
            ]
        )
    assert entries == expected
    with pytest.raises(asyncpg.RaiseError, match="Labor"):
        await run_generated_sql(pg_session, "\n".join(labor_costs(valid, user)))
