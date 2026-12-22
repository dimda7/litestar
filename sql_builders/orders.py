from sql_utils import sql_escape


def assign_parent_order(valid_rows: list[tuple[int, int, str, str]]) -> list[str]:
    sql_lines: list[str] = []
    for child_id, parent_id, child_number, parent_number in valid_rows:
        sql_lines.append(
            f"INSERT INTO public.order_to_order (id_parent, id_child) VALUES ({parent_id}, {child_id}) "
            f"ON CONFLICT (id_child) DO UPDATE SET id_parent = EXCLUDED.id_parent; "
            f"-- '{sql_escape(child_number)}' -> '{sql_escape(parent_number)}'"
        )
    return sql_lines


def labor_costs(valid_rows: list[dict], id_user: int) -> list[str]:
    lines = []
    for order in valid_rows:
        order_id = order["id_order"]
        number = sql_escape(order["order_number"])
        entries = order["labor"]
        start = min(entry["start_time"] for entry in entries)
        end = max(entry["end_time"] for entry in entries)
        duration = int((end - start).total_seconds() // 60)
        total = sum(entry["total_time"] for entry in entries)
        workers = sum(entry["total_time"] for entry in entries if entry["is_worker"])
        downtime = sum(entry["downtime"] for entry in entries)
        lines.extend(
            [
                f"DO $$ BEGIN PERFORM 1 FROM public.orders WHERE id = {order_id} "
                f"AND id_orders_status = {order['current_status']} AND id_labor_results IS NULL FOR UPDATE; "
                f"IF NOT FOUND OR EXISTS (SELECT 1 FROM public.orders_to_labor_costs WHERE id_order = {order_id}) "
                f"THEN RAISE EXCEPTION 'Labor or status changed for order {order_id}'; END IF; END $$;",
                f"INSERT INTO public.labor_results (factual_start, factual_end, duration, hours_worker, hours_student, "
                f"hours_all, summary_duration, downtime_total_time) VALUES ('{start}', '{end}', {duration}, "
                f"{workers}, {total - workers}, {total}, 0, {downtime or 'NULL'});",
                f"UPDATE public.orders SET id_labor_results = currval('public.labor_results_id_seq') WHERE id = {order_id};",
            ]
        )
        for entry in entries:
            lines.extend(
                [
                    "INSERT INTO public.labor_costs (task, id_person, start_time, end_time, total_time, is_worker, worker_type) "
                    f"VALUES ({entry['task']}, {entry['id_person']}, '{entry['start_time']}', '{entry['end_time']}', "
                    f"{entry['total_time']}, {entry['is_worker']}, '{entry['worker_type']}');",
                    "INSERT INTO public.orders_to_labor_costs (id_order, id_labor_costs) "
                    f"VALUES ({order_id}, currval('public.labor_costs_id_seq'));",
                ]
            )
        lines.extend(
            [
                "INSERT INTO public.orders_status (order_number, id_orders_status_types, date_status, id_user_change) "
                f"VALUES ('{number}', {order['id_status_type']}, LOCALTIMESTAMP, {id_user});",
                f"UPDATE public.orders SET id_orders_status = currval('public.orders_status_id_seq') WHERE id = {order_id};",
            ]
        )
    return lines
