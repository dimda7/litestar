import re
from datetime import date, datetime, time, timedelta
from functools import partial

from litestar import Controller, Request, post
from litestar.params import MultipartBody
from litestar.response import Response
from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

import sql_tasks
from controllers.order_parser import logger
from models import Orders, OrdersStatus, OrdersStatusTypes, OrderStatusTransaction, OrdersToLaborCosts, User
from sql_builders import orders as orders_sql

COLUMNS = {
    "order": "Заказ-наряд",
    "status": "Статус",
    "worker": "Работник",
    "worker_type": "Тип сотрудника",
    "task": "Задача",
    "start_date": "Дата начала",
    "start_time": "Время начала",
    "end_date": "Дата окончания",
    "end_time": "Время окончания",
    "duration": "Время",
    "downtime": "Перерыв в выполнении",
}
WORKER_TYPES = {"подрядчик": "CONTRACTOR", "работник": "WORKER", "ученик": "STUDENT"}
# The file holds Moscow time, the database stores UTC.
MOSCOW_OFFSET = timedelta(hours=3)
LOOKUP_CHUNK = 5000

_TIME_RE = re.compile(r"(\d{1,2}):(\d{2})(?::[0-5]\d)?")
# An Excel duration arrives as '55 days, 0:00:00' (str of a timedelta) or is typed as 'Ч:ММ'.
_DURATION_RE = re.compile(r"(?:(\d+) days?, )?(\d+):(\d{2})(?::[0-5]\d)?")


def parse_date(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    text = str(value or "").strip()
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%d.%m.%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    return None


def parse_time(value: object) -> time | None:
    if isinstance(value, time):
        return value
    match = _TIME_RE.fullmatch(str(value or "").strip())
    if match is None or int(match[1]) > 23 or int(match[2]) > 59:
        return None
    return time(int(match[1]), int(match[2]))


def parse_minutes(value: object) -> int | None:
    if isinstance(value, timedelta):
        return int(value.total_seconds()) // 60 if value >= timedelta(0) else None
    match = _DURATION_RE.fullmatch(str(value or "").strip())
    if match is None or int(match[3]) > 59:
        return None
    return int(match[1] or 0) * 1440 + int(match[2]) * 60 + int(match[3])


def _chunks(values: list) -> list[list]:
    return [values[start : start + LOOKUP_CHUNK] for start in range(0, len(values), LOOKUP_CHUNK)]


async def _load_orders(db_session: AsyncSession, numbers: list[str]) -> dict[str, list[dict]]:
    has_labor = exists().where(OrdersToLaborCosts.id_order == Orders.id)
    orders: dict[str, list[dict]] = {}
    for chunk in _chunks(numbers):
        result = await db_session.execute(
            select(
                Orders.id,
                Orders.order_number,
                Orders.id_orders_status,
                OrdersStatus.id_orders_status_types,
                Orders.id_labor_results.is_not(None) | has_labor,
            )
            .outerjoin(OrdersStatus, OrdersStatus.id == Orders.id_orders_status)
            .where(Orders.order_number.in_(chunk))
        )
        for id_order, number, current_status, id_status_type, labor in result:
            assert number is not None
            orders.setdefault(number, []).append(
                {
                    "id": id_order,
                    "current_status": current_status,
                    "id_status_type": id_status_type,
                    "has_labor": bool(labor),
                }
            )
    return orders


async def _load_users(db_session: AsyncSession, names: list[str]) -> dict[str, list[int]]:
    full_name = User.firstname + " " + User.lastname
    users: dict[str, list[int]] = {}
    for chunk in _chunks(names):
        result = await db_session.execute(select(User.id, full_name).where(full_name.in_(chunk)))
        for id_user, name in result:
            assert name is not None
            users.setdefault(name, []).append(id_user)
    return users


def _find_columns(rows: list[dict]) -> dict[str, str | None]:
    headers = {str(k).strip().lower(): k for k in (rows[0] if rows else {})}
    return {key: headers.get(name.lower()) for key, name in COLUMNS.items()}


def _parse_labor(
    row: dict, columns: dict[str, str], users: dict[str, list[int]]
) -> tuple[dict | None, tuple[str, str] | None]:

    def cell(key: str) -> object:
        return row.get(columns[key])

    worker = str(cell("worker") or "").strip()
    if not worker:
        return None, (COLUMNS["worker"], "Поле 'Работник' пустое")
    ids = users.get(worker, [])
    if not ids:
        return None, (COLUMNS["worker"], f"Работник не найден: '{worker}'")
    if len(ids) > 1:
        return None, (COLUMNS["worker"], f"Найдено несколько пользователей '{worker}': {sorted(ids)}")

    worker_type = WORKER_TYPES.get(str(cell("worker_type") or "").strip().lower())
    if worker_type is None:
        return None, (
            COLUMNS["worker_type"],
            f"Неизвестный тип сотрудника: '{cell('worker_type') or ''}' (ожидается Подрядчик, Работник или Ученик)",
        )

    task_text = str(cell("task") if cell("task") is not None else "").strip()
    if not re.fullmatch(r"\d+", task_text):
        return None, (COLUMNS["task"], f"Задача должна быть целым числом: '{task_text}'")

    moments: dict[str, datetime] = {}
    for side in ("start", "end"):
        day = parse_date(cell(f"{side}_date"))
        if day is None:
            field = COLUMNS[f"{side}_date"]
            return None, (field, f"Неверная дата в поле '{field}': '{cell(f'{side}_date') or ''}'")
        moment = parse_time(cell(f"{side}_time"))
        if moment is None:
            field = COLUMNS[f"{side}_time"]
            return None, (field, f"Неверное время в поле '{field}' (ожидается ЧЧ:ММ): '{cell(f'{side}_time') or ''}'")
        moments[side] = datetime.combine(day, moment) - MOSCOW_OFFSET
    if moments["end"] < moments["start"]:
        return None, (COLUMNS["end_date"], "Окончание раньше начала")

    total_time = parse_minutes(cell("duration"))
    if total_time is None:
        return None, (COLUMNS["duration"], f"Неверная длительность в поле 'Время': '{cell('duration') or ''}'")
    downtime = parse_minutes(cell("downtime")) if str(cell("downtime") or "").strip() else 0
    if downtime is None:
        field = COLUMNS["downtime"]
        return None, (field, f"Неверная длительность в поле '{field}': '{cell('downtime')}'")

    return {
        "task": int(task_text),
        "id_person": ids[0],
        "start_time": moments["start"],
        "end_time": moments["end"],
        "total_time": total_time,
        "downtime": downtime,
        "is_worker": worker_type == "WORKER",
        "worker_type": worker_type,
    }, None


async def validate_labor_costs_rows(
    db_session: AsyncSession,
    rows: list[dict],
    progress: dict | None = None,
) -> tuple[list[dict], list[dict]]:
    errors: list[dict] = []
    found = _find_columns(rows)
    missing = [COLUMNS[key] for key, column in found.items() if column is None]
    if rows and missing:
        names = ", ".join(f"'{name}'" for name in missing)
        return [{"row": 0, "field": missing[0], "message": f"В файле не найдены колонки: {names}"}], []
    columns: dict[str, str] = {key: column for key, column in found.items() if column is not None}

    if progress is not None:
        progress.update(processed=0, total=len(rows), phase="validating")

    numbers = [str(row.get(columns.get("order", "")) or "").strip() for row in rows]
    orders = await _load_orders(db_session, list(dict.fromkeys(n for n in numbers if n)))
    users = await _load_users(
        db_session, list(dict.fromkeys(str(row.get(columns.get("worker", "")) or "").strip() for row in rows))
    )
    status_types = {
        status: id_type
        for id_type, status in await db_session.execute(select(OrdersStatusTypes.id, OrdersStatusTypes.status))
    }
    transitions = set(
        (await db_session.execute(select(OrderStatusTransaction.from_id, OrderStatusTransaction.to_id))).all()
    )

    valid: dict[str, dict] = {}
    rejected: set[str] = set()
    for idx, (row, number) in enumerate(zip(rows, numbers, strict=True)):
        row_num = idx + 1

        def error(field: str, message: str, row_num: int = row_num) -> None:
            errors.append({"row": row_num, "field": field, "message": message})

        if not number:
            error(COLUMNS["order"], "Поле 'Заказ-наряд' пустое")
            continue
        status = str(row.get(columns["status"]) or "").strip()
        if number in valid:
            if status != valid[number]["status"]:
                error(
                    COLUMNS["status"],
                    f"Статус '{status}' отличается от статуса '{valid[number]['status']}' в первой строке ЗН",
                )
                continue
        elif number not in rejected:
            matches = orders.get(number, [])
            order_error: tuple[str, str] | None = None
            if not matches:
                order_error = (COLUMNS["order"], f"Заказ-наряд не найден: '{number}'")
            elif len(matches) > 1:
                order_error = (COLUMNS["order"], f"Найдено несколько заказ-нарядов '{number}'")
            elif matches[0]["has_labor"]:
                order_error = (COLUMNS["order"], f"У заказ-наряда '{number}' уже есть трудозатраты")
            elif status not in status_types:
                order_error = (COLUMNS["status"], f"Неизвестный статус: '{status}'")
            elif (matches[0]["id_status_type"], status_types[status]) not in transitions:
                order_error = (COLUMNS["status"], f"Переход заказ-наряда '{number}' в статус '{status}' не разрешён")
            if order_error is not None:
                error(*order_error)
                rejected.add(number)
                continue
            valid[number] = {
                "id_order": matches[0]["id"],
                "current_status": matches[0]["current_status"],
                "order_number": number,
                "id_status_type": status_types[status],
                "status": status,
                "labor": [],
            }
        else:
            continue

        labor, labor_error = _parse_labor(row, columns, users)
        if labor_error is not None:
            error(*labor_error)
            continue
        valid[number]["labor"].append(labor)

        if progress is not None and (idx % 20 == 0 or row_num == len(rows)):
            progress["processed"] = row_num

    if progress is not None:
        progress["processed"] = len(rows)
    return errors, [
        {key: value for key, value in order.items() if key != "status"} for order in valid.values() if order["labor"]
    ]


def _summary(total: int, valid_rows: list[dict], errors: list[dict], rowcounts: list[int]) -> tuple[str, list[str]]:
    entries = sum(len(order["labor"]) for order in valid_rows)
    return (
        f"Проставлены трудозатраты: заказ-нарядов {len(valid_rows)}, записей трудозатрат {entries}",
        [f"Rows in file: {total}, orders: {len(valid_rows)}, labor_costs: {entries}"],
    )


def _operation(request: Request) -> sql_tasks.SqlOperation:
    # id_user_change of the new orders_status row is the logged-in user
    id_user = request.session.get("user_id")
    assert isinstance(id_user, int)
    return sql_tasks.SqlOperation(
        validate=validate_labor_costs_rows,
        build=partial(orders_sql.labor_costs, id_user=id_user),
        log_name="order_labor_costs",
        log_title="order labor costs + status",
        summary=_summary,
        empty_message="Нет заказ-нарядов для обновления",
        logger=logger,
    )


class LaborCostsController(Controller):
    path = "/order-parser"

    @post("/labor-costs/generate-sql/start")
    async def generate_sql_start(self, request: Request, data: MultipartBody[dict]) -> Response:
        return sql_tasks.start_generate(data, _operation(request))

    @post("/labor-costs/execute-sql/start")
    async def execute_sql_start(self, request: Request, data: MultipartBody[dict]) -> Response:
        return sql_tasks.start_execute(data, _operation(request))
