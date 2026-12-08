"""Validation tests for validate_launch_rows (controllers/ptoir_parser/launch.py)."""

from datetime import datetime, timezone

from controllers.ptoir_parser.launch import validate_launch_rows
from tests.conftest import make_active, make_counter_type, make_ptoir, make_ptoir_level_warning


def make_row(
    number_ptoir="ТО0001", active="", counter_type="Пробег", interval=2, date_activation=None, service_value=1000
) -> dict:
    return {
        "ПТОиР": number_ptoir,
        "Актив": active,
        "Тип счетчика": counter_type,
        "Интервал": interval,
        "Дата активации": date_activation or datetime(2026, 7, 13),
        "Данные последнего обслуживания": service_value,
    }


async def validate(db_session, rows):
    return await validate_launch_rows(db_session, rows)


def error_fields(errors: list[dict]) -> list[str]:
    return [e["field"] for e in errors]


async def test_valid_mileage_row_passes(db_session):
    ct_id = await make_counter_type(db_session, "Пробег")
    ptoir_id = await make_ptoir(db_session, "ТО0001")
    lw_id = await make_ptoir_level_warning(db_session, ptoir_id, ct_id)

    errors, valid_rows = await validate(db_session, [make_row(service_value=7362771)])

    assert errors == []
    assert valid_rows == [(ptoir_id, datetime(2026, 7, 13, 0, 0), 2, lw_id, 7362771)]


async def test_mileage_stored_as_text_passes(db_session):
    ct_id = await make_counter_type(db_session, "Пробег")
    ptoir_id = await make_ptoir(db_session, "ТО0001")
    lw_id = await make_ptoir_level_warning(db_session, ptoir_id, ct_id)

    errors, valid_rows = await validate(db_session, [make_row(service_value=" 3753457 ")])

    assert errors == []
    assert valid_rows == [(ptoir_id, datetime(2026, 7, 13, 0, 0), 2, lw_id, 3753457)]


async def test_missing_ptoir_reported(db_session):
    await make_counter_type(db_session, "Пробег")

    errors, valid_rows = await validate(db_session, [make_row(number_ptoir="ТО9999")])

    assert valid_rows == []
    assert error_fields(errors) == ["ПТОиР"]
    assert "ПТОиР не найден" in errors[0]["message"]


async def test_missing_counter_type_reported(db_session):
    await make_ptoir(db_session, "ТО0001")

    errors, valid_rows = await validate(db_session, [make_row(counter_type="Неизвестный")])

    assert valid_rows == []
    assert error_fields(errors) == ["Тип счетчика"]
    assert "Тип счетчика не найден" in errors[0]["message"]


async def test_missing_level_warning_reported(db_session):
    await make_counter_type(db_session, "Пробег")
    await make_ptoir(db_session, "ТО0001")
    # no ptoir_level_warning exists for this ПТОиР and counter type

    errors, valid_rows = await validate(db_session, [make_row()])

    assert valid_rows == []
    assert error_fields(errors) == ["*"]
    assert "Уровень предупреждения не найден" in errors[0]["message"]


async def test_active_mismatch_reported(db_session):
    ct_id = await make_counter_type(db_session, "Пробег")
    await make_active(db_session, "SPV000001")
    other_active_id = await make_active(db_session, "SPV000002")
    ptoir_id = await make_ptoir(db_session, "ТО0001", id_active=other_active_id)
    await make_ptoir_level_warning(db_session, ptoir_id, ct_id)

    errors, valid_rows = await validate(db_session, [make_row(active="SPV000001")])

    assert valid_rows == []
    assert error_fields(errors) == ["Актив"]
    assert "не соответствует" in errors[0]["message"]


async def test_unknown_active_reported(db_session):
    ct_id = await make_counter_type(db_session, "Пробег")
    ptoir_id = await make_ptoir(db_session, "ТО0001")
    await make_ptoir_level_warning(db_session, ptoir_id, ct_id)

    errors, valid_rows = await validate(db_session, [make_row(active="НЕТ_ТАКОГО")])

    assert valid_rows == []
    assert error_fields(errors) == ["Актив"]
    assert "Актив не найден" in errors[0]["message"]


async def test_invalid_interval_reported(db_session):
    ct_id = await make_counter_type(db_session, "Пробег")
    ptoir_id = await make_ptoir(db_session, "ТО0001")
    await make_ptoir_level_warning(db_session, ptoir_id, ct_id)

    errors, valid_rows = await validate(db_session, [make_row(interval="не число")])

    assert valid_rows == []
    assert error_fields(errors) == ["Интервал"]
    assert "Некорректный интервал" in errors[0]["message"]


async def test_time_based_service_value_parsed_as_epoch(db_session):
    ct_id = await make_counter_type(db_session, "Время")
    ptoir_id = await make_ptoir(db_session, "ТО0001")
    lw_id = await make_ptoir_level_warning(db_session, ptoir_id, ct_id)

    errors, valid_rows = await validate(
        db_session, [make_row(counter_type="Время", service_value="01.01.2026 00:00:00")]
    )

    assert errors == []
    assert len(valid_rows) == 1
    assert valid_rows[0][0] == ptoir_id
    assert valid_rows[0][3] == lw_id
    assert isinstance(valid_rows[0][4], int)


async def test_iso_date_string_keeps_month(db_session):
    # rows reach the validator through parser_storage's JSON, which turns the
    # Excel datetime into "YYYY-MM-DD HH:MM:SS" — dayfirst must not swap it
    ct_id = await make_counter_type(db_session, "Пробег")
    ptoir_id = await make_ptoir(db_session, "ТО0001")
    lw_id = await make_ptoir_level_warning(db_session, ptoir_id, ct_id)

    errors, valid_rows = await validate(db_session, [make_row(date_activation="2014-06-01 00:00:00")])

    assert errors == []
    assert valid_rows == [(ptoir_id, datetime(2014, 6, 1, 0, 0), 2, lw_id, 1000)]


async def test_dotted_date_string_is_day_first(db_session):
    ct_id = await make_counter_type(db_session, "Пробег")
    ptoir_id = await make_ptoir(db_session, "ТО0001")
    await make_ptoir_level_warning(db_session, ptoir_id, ct_id)

    errors, valid_rows = await validate(db_session, [make_row(date_activation="01.06.2014 00:00:00")])

    assert errors == []
    assert valid_rows[0][1] == datetime(2014, 6, 1, 0, 0)


async def test_iso_service_date_string_keeps_month(db_session):
    ct_id = await make_counter_type(db_session, "Время")
    ptoir_id = await make_ptoir(db_session, "ТО0001")
    await make_ptoir_level_warning(db_session, ptoir_id, ct_id)

    errors, valid_rows = await validate(
        db_session, [make_row(counter_type="Время", service_value="2014-06-01 03:00:00")]
    )

    assert errors == []
    assert valid_rows[0][4] == int(datetime(2014, 6, 1, tzinfo=timezone.utc).timestamp())
