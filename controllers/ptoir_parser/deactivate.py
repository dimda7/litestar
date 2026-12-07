from functools import partial

from litestar import Controller, Request, post
from litestar.params import MultipartBody
from litestar.response import Response
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

import sql_tasks
from models import Ptoir
from sql_builders import ptoir as ptoir_sql

from .common import PATH, cell_numbers, chunks, find_column, logger, match_rows


async def validate_deactivate_rows(
    db_session: AsyncSession,
    rows: list[dict],
    progress: dict | None = None,
) -> tuple[list[dict], list[dict]]:
    """Validate the Excel rows for 'деактивировать ПТОиР': valid_rows holds every
    ПТОиР (id, number_ptoir) with a number from the 'ПТОиР' column."""
    ptoir_column = find_column(rows, "птоир")
    if rows and ptoir_column is None:
        return [{"row": 0, "field": "ПТОиР", "message": "В файле не найдена колонка 'ПТОиР'"}], []

    status = await db_session.execute(
        text("SELECT id FROM public.ptoir_status_types WHERE status = :status"),
        {"status": ptoir_sql.INACTIVE_STATUS},
    )
    if status.first() is None:
        message = f"Статус '{ptoir_sql.INACTIVE_STATUS}' не найден в ptoir_status_types"
        return [{"row": 0, "field": "*", "message": message}], []

    if progress is not None:
        progress.update(processed=0, total=len(rows), phase="validating")

    numbers = cell_numbers(rows, ptoir_column)
    ptoirs: dict[object, list[dict]] = {}
    for chunk in chunks(list(dict.fromkeys(n for n in numbers if n))):
        result = await db_session.execute(
            select(Ptoir.id, Ptoir.number_ptoir).where(Ptoir.number_ptoir.in_(chunk)).order_by(Ptoir.id)
        )
        for id_ptoir, number_ptoir in result:
            ptoirs.setdefault(number_ptoir, []).append({"id": id_ptoir, "number_ptoir": number_ptoir})
    errors, matched = match_rows(numbers, ptoirs, "ПТОиР")

    if progress is not None:
        progress["processed"] = len(rows)
    return errors, [ptoir for number in matched for ptoir in ptoirs[number]]


def _deactivate_summary(
    total: int, valid_rows: list[dict], errors: list[dict], rowcounts: list[int]
) -> tuple[str, list[str]]:
    return f"Деактивировано ПТОиР: {len(valid_rows)}", [f"Rows in file: {total}, ptoir deactivated: {len(valid_rows)}"]


def _operation(request: Request) -> sql_tasks.SqlOperation:
    # id_user_change of the new ptoir_status row is the logged-in user
    id_user = request.session.get("user_id")
    assert isinstance(id_user, int)
    return sql_tasks.SqlOperation(
        validate=validate_deactivate_rows,
        build=partial(ptoir_sql.deactivate, id_user=id_user),
        log_name="deactivate_ptoir",
        log_title="PTOIR deactivate",
        summary=_deactivate_summary,
        empty_message="Нет ПТОиР для деактивации",
        logger=logger,
    )


class DeactivatePtoirController(Controller):
    path = PATH

    @post("/deactivate/generate-sql/start")
    async def generate_sql_start(self, request: Request, data: MultipartBody[dict]) -> Response:
        return sql_tasks.start_generate(data, _operation(request))

    @post("/deactivate/execute-sql/start")
    async def execute_sql_start(self, request: Request, data: MultipartBody[dict]) -> Response:
        return sql_tasks.start_execute(data, _operation(request))
