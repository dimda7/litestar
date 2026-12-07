"""'Деактивировать ПТОиР' against a real PostgreSQL copy: currval of the ptoir_status
sequence and the ptoir_status_types lookup only exist on the real schema."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from controllers.ptoir_parser.deactivate import validate_deactivate_rows
from sql_builders import ptoir as ptoir_sql
from tests.pg.conftest import run_generated_sql
from tests.pg.factories import TEST_PREFIX


async def insert(session: AsyncSession, sql: str, **params: object) -> int:
    return await session.scalar(text(f"{sql} RETURNING id"), params)


async def make_ptoir(session: AsyncSession, number: str) -> tuple[int, int]:
    id_status = await insert(
        session,
        "INSERT INTO public.ptoir_status (number_ptoir, main_number_ptoir, id_ptoir_status_types) "
        "VALUES (:n, :m, (SELECT id FROM public.ptoir_status_types WHERE status = 'ACTIVE'))",
        n=number,
        m=f"{number}-main",
    )
    id_ptoir = await insert(
        session,
        "INSERT INTO public.ptoir (number_ptoir, id_ptoir_status, is_active) VALUES (:n, :s, TRUE)",
        n=number,
        s=id_status,
    )
    return id_ptoir, id_status


async def test_ptoir_gets_a_new_inactive_status(pg_session: AsyncSession) -> None:
    number = f"{TEST_PREFIX}-ptoir-deact"
    other = f"{TEST_PREFIX}-ptoir-keep"
    id_ptoir, id_old_status = await make_ptoir(pg_session, number)
    id_other, id_other_status = await make_ptoir(pg_session, other)
    id_user = await pg_session.scalar(text("SELECT min(id) FROM public.fdw_users"))

    errors, valid_rows = await validate_deactivate_rows(pg_session, [{"ПТОиР": number}])
    assert errors == []
    await run_generated_sql(pg_session, "\n".join(ptoir_sql.deactivate(valid_rows, id_user)))

    ptoir = (
        await pg_session.execute(
            text(
                "SELECT p.id_ptoir_status, p.is_active, s.number_ptoir, s.main_number_ptoir, t.status, "
                "s.id_user_change, s.date_status IS NOT NULL FROM public.ptoir p "
                "JOIN public.ptoir_status s ON s.id = p.id_ptoir_status "
                "JOIN public.ptoir_status_types t ON t.id = s.id_ptoir_status_types WHERE p.id = :p"
            ),
            {"p": id_ptoir},
        )
    ).one()
    assert ptoir[0] != id_old_status
    assert tuple(ptoir[1:]) == (False, number, f"{number}-main", "INACTIVE", id_user, True)

    history = await pg_session.scalar(
        text("SELECT count(*) FROM public.ptoir_status WHERE number_ptoir = :n"), {"n": number}
    )
    assert history == 2
    untouched = (
        await pg_session.execute(
            text("SELECT id_ptoir_status, is_active FROM public.ptoir WHERE id = :p"), {"p": id_other}
        )
    ).one()
    assert tuple(untouched) == (id_other_status, True)


async def test_unknown_and_empty_numbers_block_the_file(pg_session: AsyncSession) -> None:
    number = f"{TEST_PREFIX}-ptoir-deact"
    await make_ptoir(pg_session, number)

    errors, _ = await validate_deactivate_rows(
        pg_session, [{"ПТОиР": number}, {"ПТОиР": f"{TEST_PREFIX}-missing"}, {"ПТОиР": None}]
    )
    assert [e["row"] for e in errors] == [2, 3]
