from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from controllers.order_labor_costs import validate_labor_costs_rows
from models import Orders, OrdersStatus, OrdersStatusTypes, OrderStatusTransaction, OrdersToLaborCosts, User
from tests.conftest import make_order

CONTRACTOR = '. ООО "ЕПК Бренко"'


async def setup_statuses(db_session: AsyncSession) -> None:
    db_session.add_all(
        [
            OrdersStatusTypes(id=1, status="WAPPR"),
            OrdersStatusTypes(id=6, status="INPRG"),
            OrdersStatusTypes(id=10, status="WODONE"),
            OrderStatusTransaction(id=1, from_id=1, to_id=10),
        ]
    )
    await db_session.flush()


async def make_user(db_session: AsyncSession, firstname: str = ".", lastname: str = 'ООО "ЕПК Бренко"') -> int:
    user = User(firstname=firstname, lastname=lastname, is_user=False)
    db_session.add(user)
    await db_session.flush()
    return user.id


async def make_order_in_status(db_session: AsyncSession, number: str, id_status_type: int = 1) -> int:
    id_order = await make_order(db_session, number)
    status = OrdersStatus(order_number=number, id_orders_status_types=id_status_type)
    db_session.add(status)
    await db_session.flush()
    order = await db_session.get(Orders, id_order)
    order.id_orders_status = status.id
    await db_session.flush()
    return id_order


def make_row(order: str = "ЗН000891211", **overrides: object) -> dict:
    row = {
        "Заказ-наряд": order,
        "Статус": "WODONE",
        "Работник": CONTRACTOR,
        "Группа": "Подрядчик",
        "Тип сотрудника": "Подрядчик",
        "Задача": "0",
        "Дата начала": "2026-10-07 00:00:00",
        "Время начала": "00:00",
        "Дата окончания": "2026-12-01 00:00:00",
        "Время окончания": "00:00",
        "Время": "55 days, 0:00:00",
        "Перерыв в выполнении": "0:00:00",
    }
    row.update(overrides)
    return row


async def test_contractor_row_passes(db_session: AsyncSession) -> None:
    await setup_statuses(db_session)
    id_user = await make_user(db_session)
    id_order = await make_order_in_status(db_session, "ЗН000891211")

    errors, valid = await validate_labor_costs_rows(db_session, [make_row()])

    assert errors == []
    assert valid == [
        {
            "id_order": id_order,
            "current_status": (await db_session.get(Orders, id_order)).id_orders_status,
            "order_number": "ЗН000891211",
            "id_status_type": 10,
            "labor": [
                {
                    "task": 0,
                    "id_person": id_user,
                    "start_time": datetime(2026, 10, 6, 21, 0),
                    "end_time": datetime(2026, 11, 30, 21, 0),
                    "total_time": 79200,
                    "downtime": 0,
                    "is_worker": False,
                    "worker_type": "CONTRACTOR",
                }
            ],
        }
    ]


async def test_missing_columns_reported(db_session: AsyncSession) -> None:
    row = make_row()
    del row["Задача"], row["Время"]

    errors, valid = await validate_labor_costs_rows(db_session, [row])

    assert errors == [{"row": 0, "field": "Задача", "message": "В файле не найдены колонки: 'Задача', 'Время'"}]
    assert valid == []


async def errors_for(db_session: AsyncSession, rows: list[dict]) -> list[tuple[int, str, str]]:
    errors, valid = await validate_labor_costs_rows(db_session, rows)
    return [(e["row"], e["field"], e["message"]) for e in errors]


async def test_unknown_order_reported(db_session: AsyncSession) -> None:
    await setup_statuses(db_session)
    await make_user(db_session)

    assert await errors_for(db_session, [make_row("ЗН-NOPE")]) == [
        (1, "Заказ-наряд", "Заказ-наряд не найден: 'ЗН-NOPE'")
    ]


async def test_order_with_labor_costs_reported(db_session: AsyncSession) -> None:
    await setup_statuses(db_session)
    await make_user(db_session)
    id_order = await make_order_in_status(db_session, "ЗН000891211")
    db_session.add(OrdersToLaborCosts(id_order=id_order, id_labor_costs=1))
    await db_session.flush()

    assert await errors_for(db_session, [make_row()]) == [
        (1, "Заказ-наряд", "У заказ-наряда 'ЗН000891211' уже есть трудозатраты")
    ]


async def test_order_with_labor_results_reported(db_session: AsyncSession) -> None:
    await setup_statuses(db_session)
    await make_user(db_session)
    id_order = await make_order_in_status(db_session, "ЗН000891211")
    (await db_session.get(Orders, id_order)).id_labor_results = 5
    await db_session.flush()

    assert await errors_for(db_session, [make_row()]) == [
        (1, "Заказ-наряд", "У заказ-наряда 'ЗН000891211' уже есть трудозатраты")
    ]


async def test_unknown_status_reported(db_session: AsyncSession) -> None:
    await setup_statuses(db_session)
    await make_user(db_session)
    await make_order_in_status(db_session, "ЗН000891211")

    assert await errors_for(db_session, [make_row(Статус="DONE")]) == [(1, "Статус", "Неизвестный статус: 'DONE'")]


async def test_forbidden_transition_reported(db_session: AsyncSession) -> None:
    await setup_statuses(db_session)
    await make_user(db_session)
    await make_order_in_status(db_session, "ЗН000891211", id_status_type=6)

    assert await errors_for(db_session, [make_row()]) == [
        (1, "Статус", "Переход заказ-наряда 'ЗН000891211' в статус 'WODONE' не разрешён")
    ]


async def test_different_statuses_of_one_order_reported(db_session: AsyncSession) -> None:
    await setup_statuses(db_session)
    await make_user(db_session)
    await make_order_in_status(db_session, "ЗН000891211")

    assert await errors_for(db_session, [make_row(), make_row(Статус="WAPPR")]) == [
        (2, "Статус", "Статус 'WAPPR' отличается от статуса 'WODONE' в первой строке ЗН")
    ]


async def test_unknown_worker_reported(db_session: AsyncSession) -> None:
    await setup_statuses(db_session)
    await make_order_in_status(db_session, "ЗН000891211")

    assert await errors_for(db_session, [make_row()]) == [(1, "Работник", f"Работник не найден: '{CONTRACTOR}'")]


async def test_ambiguous_worker_reported(db_session: AsyncSession) -> None:
    await setup_statuses(db_session)
    first = await make_user(db_session)
    second = await make_user(db_session)
    await make_order_in_status(db_session, "ЗН000891211")

    assert await errors_for(db_session, [make_row()]) == [
        (1, "Работник", f"Найдено несколько пользователей '{CONTRACTOR}': {[first, second]}")
    ]


async def test_unknown_worker_type_reported(db_session: AsyncSession) -> None:
    await setup_statuses(db_session)
    await make_user(db_session)
    await make_order_in_status(db_session, "ЗН000891211")

    assert await errors_for(db_session, [make_row(**{"Тип сотрудника": "Стажёр"})]) == [
        (1, "Тип сотрудника", "Неизвестный тип сотрудника: 'Стажёр' (ожидается Подрядчик, Работник или Ученик)")
    ]


async def test_non_integer_task_reported(db_session: AsyncSession) -> None:
    await setup_statuses(db_session)
    await make_user(db_session)
    await make_order_in_status(db_session, "ЗН000891211")

    assert await errors_for(db_session, [make_row(Задача="1.5")]) == [
        (1, "Задача", "Задача должна быть целым числом: '1.5'")
    ]


async def test_bad_date_time_and_duration_reported(db_session: AsyncSession) -> None:
    await setup_statuses(db_session)
    await make_user(db_session)
    for n in range(1, 6):
        await make_order_in_status(db_session, f"ЗН{n}")

    rows = [
        make_row("ЗН1", **{"Дата начала": ""}),
        make_row("ЗН2", **{"Время окончания": "25:00"}),
        make_row("ЗН3", **{"Дата окончания": "06.10.2026"}),
        make_row("ЗН4", Время="много"),
        make_row("ЗН5", **{"Перерыв в выполнении": "-1 day, 23:00:00"}),
    ]

    assert await errors_for(db_session, rows) == [
        (1, "Дата начала", "Неверная дата в поле 'Дата начала': ''"),
        (2, "Время окончания", "Неверное время в поле 'Время окончания' (ожидается ЧЧ:ММ): '25:00'"),
        (3, "Дата окончания", "Окончание раньше начала"),
        (4, "Время", "Неверная длительность в поле 'Время': 'много'"),
        (5, "Перерыв в выполнении", "Неверная длительность в поле 'Перерыв в выполнении': '-1 day, 23:00:00'"),
    ]


async def test_typed_and_native_cell_formats_accepted(db_session: AsyncSession) -> None:
    await setup_statuses(db_session)
    await make_user(db_session)
    await make_order_in_status(db_session, "ЗН000891211")

    rows = [
        make_row(
            **{
                "Дата начала": datetime(2026, 10, 7),
                "Время начала": "08:30",
                "Дата окончания": "08.10.2026",
                "Время окончания": "17:00:00",
                "Время": "32:30",
                "Перерыв в выполнении": "",
            }
        ),
        make_row(**{"Время": timedelta(hours=2, minutes=15), "Перерыв в выполнении": timedelta(minutes=30)}),
    ]
    errors, valid = await validate_labor_costs_rows(db_session, rows)

    assert errors == []
    first, second = valid[0]["labor"]
    assert (first["start_time"], first["end_time"]) == (datetime(2026, 10, 7, 5, 30), datetime(2026, 10, 8, 14, 0))
    assert (first["total_time"], first["downtime"]) == (1950, 0)
    assert (second["total_time"], second["downtime"]) == (135, 30)


async def test_several_rows_of_one_order_and_any_header_case(db_session: AsyncSession) -> None:
    await setup_statuses(db_session)
    contractor = await make_user(db_session)
    worker = await make_user(db_session, "Иван", "Петров")
    id_order = await make_order_in_status(db_session, "ЗН000891211")

    rows = [
        {f" {key.upper()} ": value for key, value in make_row().items()},
        {
            f" {key.upper()} ": value
            for key, value in make_row(Работник="Иван Петров", **{"Тип сотрудника": "работник", "Задача": 10}).items()
        },
    ]
    errors, valid = await validate_labor_costs_rows(db_session, rows)

    assert errors == []
    assert [(o["id_order"], len(o["labor"])) for o in valid] == [(id_order, 2)]
    assert [(e["id_person"], e["task"], e["is_worker"], e["worker_type"]) for e in valid[0]["labor"]] == [
        (contractor, 0, False, "CONTRACTOR"),
        (worker, 10, True, "WORKER"),
    ]


async def test_invalid_seconds_and_date_suffix(db_session: AsyncSession) -> None:
    await setup_statuses(db_session)
    await make_user(db_session)
    await make_order_in_status(db_session, "ЗН000891211")
    rows = [
        make_row(**{"Время начала": "00:00:90"}),
        make_row(Время="1:00:99"),
        make_row(**{"Дата начала": "07.10.2026 bad"}),
    ]
    assert [(row, field) for row, field, _ in await errors_for(db_session, rows)] == [
        (1, "Время начала"),
        (2, "Время"),
        (3, "Дата начала"),
    ]


async def test_reversed_interval_within_minute(db_session: AsyncSession) -> None:
    await setup_statuses(db_session)
    await make_user(db_session)
    await make_order_in_status(db_session, "ЗН000891211")
    row = make_row(**{"Дата окончания": "07.10.2026", "Время начала": "10:00:59", "Время окончания": "10:00:01"})
    assert await errors_for(db_session, [row]) == [(1, "Дата окончания", "Окончание раньше начала")]


async def test_later_rows_checked_after_invalid_status(db_session: AsyncSession) -> None:
    await setup_statuses(db_session)
    await make_user(db_session)
    await make_order_in_status(db_session, "ЗН000891211")
    rows = [make_row(Статус="UNKNOWN"), make_row(Работник="Missing")]
    assert [(row, field) for row, field, _ in await errors_for(db_session, rows)] == [(1, "Статус"), (2, "Работник")]
