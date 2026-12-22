# Order parser

## Проставить трудозатраты (#50)

After upload, both actions post all rows to the labor-costs routes under
`/order-parser`. The request binds the signed-in user's ID to the same SQL
builder for download and execution. Validation errors block the whole file.
The page uses the shared progress endpoint. Successful executions log the SQL
and both counts under `order_labor_costs`.

Headers ignore case and outer whitespace. Required columns are Заказ-наряд,
Статус, Работник, Тип сотрудника, Задача, Дата начала, Время начала,
Дата окончания, Время окончания, Время and Перерыв в выполнении. Ignore Группа.
Match exactly one order and one user by `firstname || ' ' || lastname`.
Contractors may have `is_user = false`. Select only the ID and name to avoid
foreign-table column drift. The task is a nonnegative integer, with 0 for the
whole order. No task lookup or shift overlap check is required.

All rows for an order must agree on a target in `orders_status_types`.
Check the transition from the current status in `fdw_order_status_transactions`.
Reject an existing result or any labor link. Before writing, lock the order
and verify that its status pointer and absence of labor still hold, including
when a downloaded script is run later.

Combine Excel or ДД.ММ.ГГГГ dates with clock times and subtract three hours
to store Moscow timestamps in UTC. Excel durations survive JSON as strings
such as `55 days, 0:00:00`. Text durations accept hours above 24. Empty
breaks count as zero. Reject negative durations and reversed intervals.

Each row adds a labor_costs entry linked through orders_to_labor_costs.
Leave labor_costs.id_order null. Подрядчик, Работник and Ученик map to
CONTRACTOR, WORKER and STUDENT. Only WORKER sets is_worker.

Each order gets one labor_results row. All totals are minutes. Duration spans
the earliest start to the latest end. Sum Время independently into hours_all,
hours_worker for workers and hours_student for everyone else. This follows
Grom contractor data where twelve 720-minute shifts give 12960 hours_student
and zero hours_worker. Set summary_duration to zero and downtime_total_time
to the sum of breaks or NULL for zero. Leave other downtime fields null.

Append orders_status with LOCALTIMESTAMP and the signed-in user. Use currval
of each insert's sequence in the same transaction. Only id_labor_results and
id_orders_status change on orders. Leave completion, master and update fields
untouched.
