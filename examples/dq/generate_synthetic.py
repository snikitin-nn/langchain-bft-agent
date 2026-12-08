"""Генератор синтетических данных графика с известными дефектами.

Нужен, чтобы отчёт о качестве данных показывал не «на демо-данных всё хорошо»,
а обнаружение конкретных внедрённых ошибок: сколько внедрили, сколько нашли.

Результат: synthetic.sql (вставки) и ground_truth.json (что именно внедрено).
"""
from __future__ import annotations

import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

RNG = random.Random(20261207)
OUT = Path(__file__).resolve().parent
TZ = timezone(timedelta(hours=3))

N_PARTICIPANTS = 300
N_MINISTRIES = 12
N_TASKS = 60
N_SHIFTS = 1500

ROLES = ["participant", "responsible", "coordinator"]
CHANNELS = ["push", "email", "sms", "telegram"]
TEMPLATES = ["shift_assigned", "confirm_reminder", "escalation_coordinator", "shift_declined"]


def uid(prefix: str, index: int) -> str:
    return f"{prefix}0000000-0000-4000-8000-{index:012d}"


def ts(moment: datetime) -> str:
    return moment.astimezone(TZ).strftime("%Y-%m-%d %H:%M:%S+03")


def sql_escape(value: str) -> str:
    return value.replace("'", "''")


def main() -> int:
    now = datetime(2026, 12, 7, 12, 0, tzinfo=TZ)
    defects: dict[str, int] = {}

    # --- участники -----------------------------------------------------------
    participants = []
    for i in range(1, N_PARTICIPANTS + 1):
        participants.append({
            "id": uid("a", i),
            "name": f"Участник {i:03d}",
            "email": f"user{i:03d}@nbc.local",
            "phone": f"+7900{i:07d}",
            "status": "active",
            "created": now - timedelta(days=RNG.randint(30, 900)),
        })

    # дефект: пустой телефон
    phone_nulls = 20
    for person in RNG.sample(participants, phone_nulls):
        person["phone"] = None
    defects["participant.phone IS NULL"] = phone_nulls

    # дефект: дубли почты в разном регистре
    email_dups = 6
    for person in RNG.sample(participants, email_dups):
        twin = RNG.choice([p for p in participants if p is not person and p["phone"]])
        person["email"] = twin["email"].upper()
    defects["дубли email без учёта регистра"] = email_dups

    # --- служения и задачи ---------------------------------------------------
    ministries = []
    for i in range(1, N_MINISTRIES + 1):
        ministries.append({
            "id": uid("b", i),
            "code": f"MIN-{i:02d}",
            "name": f"Служение {i:02d}",
            "coordinator": participants[i]["id"],
            "responsible": participants[i + 20]["id"],
            "active": True,
        })

    # дефект: служение без ответственного
    resp_missing = 2
    for ministry in RNG.sample(ministries, resp_missing):
        ministry["responsible"] = None
    defects["ministry.responsible_id IS NULL"] = resp_missing

    tasks = []
    for i in range(1, N_TASKS + 1):
        ministry = ministries[(i - 1) % N_MINISTRIES]
        tasks.append({
            "id": uid("c", i),
            "ministry": ministry["id"],
            "code": f"TASK-{i:03d}",
            "name": f"Задача {i:03d}",
        })

    # --- справочник участников служений -------------------------------------
    memberships = []
    for person in participants:
        ministry = ministries[RNG.randrange(N_MINISTRIES)]
        memberships.append({"ministry": ministry["id"], "participant": person["id"], "left": None})

    # дефект: у одного служения нет участников
    empty_ministry = ministries[-1]
    memberships = [m for m in memberships if m["ministry"] != empty_ministry["id"]]
    # задачи пустого служения переносим: иначе на его смены некого назначить
    # и проверка «исполнитель вне справочника» ловила бы генератор, а не дефект
    for task in tasks:
        if task["ministry"] == empty_ministry["id"]:
            task["ministry"] = ministries[0]["id"]
    defects["служение без участников"] = 1

    # --- смены ---------------------------------------------------------------
    shifts = []
    for i in range(1, N_SHIFTS + 1):
        task = tasks[RNG.randrange(N_TASKS)]
        status = RNG.choice(["planned", "confirmed", "confirmed", "confirmed", "vacant", "cancelled"])
        # Запланированные смены по умолчанию ставятся в будущее: если раскидать их
        # наугад, проверка «planned в прошлом» ловит генератор, а не внедрённый дефект.
        days = RNG.randint(1, 60) if status == "planned" else RNG.randint(-45, 60)
        start = now + timedelta(
            days=days,
            hours=RNG.choice([8, 10, 12, 17]),
            minutes=RNG.randint(0, 59),
            seconds=RNG.randint(0, 59),
        )
        duration = timedelta(hours=RNG.choice([2, 3, 4]))
        shifts.append({
            "id": uid("d", i),
            "task": task["id"],
            "starts": start,
            "ends": start + duration,
            "status": status,
            "confirmed_at": None,
            "created_by": participants[RNG.randrange(N_PARTICIPANTS)]["id"],
        })

    # --- назначения ----------------------------------------------------------
    assignments = []
    member_by_ministry: dict[str, list[str]] = {}
    for membership in memberships:
        member_by_ministry.setdefault(membership["ministry"], []).append(membership["participant"])

    task_ministry = {task["id"]: task["ministry"] for task in tasks}
    for shift in shifts:
        ministry = task_ministry[shift["task"]]
        pool = member_by_ministry.get(ministry) or [participants[0]["id"]]
        if shift["status"] in ("planned", "confirmed"):
            participant = RNG.choice(pool)
            assignments.append({
                "id": uid("e", len(assignments) + 1),
                "shift": shift["id"],
                "participant": participant,
                "released": None,
                "reason": None,
                "ministry": ministry,
            })
            if shift["status"] == "confirmed":
                shift["confirmed_at"] = shift["starts"] - timedelta(hours=RNG.randint(1, 20))

    # Класс «confirmed без confirmed_at» схема не пропускает (shift_confirmed_at_ck),
    # поэтому он не внедряется, а фиксируется как защита ограничением.
    prevented_by_schema = [
        "confirmed без confirmed_at - ограничение shift_confirmed_at_ck",
        "два действующих назначения на смену - индекс shift_one_assignee_uq",
    ]

    # дефект: запланированная смена без исполнителя
    planned_without = 30
    planned_ids = [s["id"] for s in shifts if s["status"] == "planned"]
    assigned_ids = {a["shift"] for a in assignments}
    planned_no_assign = [sid for sid in planned_ids if sid in assigned_ids][:planned_without]
    assignments = [a for a in assignments if a["shift"] not in planned_no_assign]
    defects["planned без исполнителя"] = len(planned_no_assign)

    # дефект: вакантная смена с действующим исполнителем
    vacant_with = 20
    vacant_ids = [s["id"] for s in shifts if s["status"] == "vacant"]
    for sid in vacant_ids[:vacant_with]:
        shift = next(s for s in shifts if s["id"] == sid)
        ministry = task_ministry[shift["task"]]
        pool = member_by_ministry.get(ministry) or [participants[0]["id"]]
        assignments.append({
            "id": uid("e", len(assignments) + 1),
            "shift": sid,
            "participant": RNG.choice(pool),
            "released": None,
            "reason": None,
            "ministry": ministry,
        })
    defects["vacant с исполнителем"] = vacant_with

    # дефект: отменённая смена с исполнителем (берём те, где назначения ещё нет,
    # иначе упрёмся в индекс одного действующего назначения)
    cancelled_with = 12
    busy = {a["shift"] for a in assignments if a["released"] is None}
    cancelled_ids = [s["id"] for s in shifts if s["status"] == "cancelled" and s["id"] not in busy]
    added_cancelled = 0
    for sid in cancelled_ids[:cancelled_with]:
        shift = next(s for s in shifts if s["id"] == sid)
        ministry = task_ministry[shift["task"]]
        pool = member_by_ministry.get(ministry) or [participants[0]["id"]]
        assignments.append({
            "id": uid("e", len(assignments) + 1),
            "shift": sid,
            "participant": RNG.choice(pool),
            "released": None,
            "reason": None,
            "ministry": ministry,
        })
        added_cancelled += 1
    defects["cancelled с исполнителем"] = added_cancelled

    # дефект: исполнитель вне справочника участников служения
    outside_member = 18
    for assignment in RNG.sample(assignments, outside_member):
        assignment["participant"] = participants[RNG.randrange(N_PARTICIPANTS)]["id"]
    defects["исполнитель вне справочника служения"] = outside_member

    # Два действующих назначения на смену запрещены индексом shift_one_assignee_uq,
    # поэтому в данные этот класс не внедряется - см. prevented_by_schema.

    # дефект: смены в прошлом со статусом planned
    past_planned = 40
    candidates = [s for s in shifts if s["status"] == "planned"]
    for shift in candidates[:past_planned]:
        shift["starts"] = now - timedelta(days=RNG.randint(1, 20))
        shift["ends"] = shift["starts"] + timedelta(hours=3)
    defects["planned в прошлом"] = min(past_planned, len(candidates))

    # дефект: неверная длительность
    long_shifts = 12
    short_shifts = 9
    editable = [s for s in shifts if s["status"] in ("confirmed", "planned")]
    for shift in RNG.sample(editable, long_shifts):
        shift["ends"] = shift["starts"] + timedelta(hours=RNG.randint(13, 20))
    defects["длительность больше 12 часов"] = long_shifts
    for shift in RNG.sample([s for s in editable if s not in shifts[:0]], short_shifts):
        shift["ends"] = shift["starts"] + timedelta(minutes=RNG.randint(5, 25))
    defects["длительность меньше 30 минут"] = short_shifts

    # дефект: смены через год и больше
    far_future = 5
    for shift in RNG.sample(shifts, far_future):
        shift["starts"] = now + timedelta(days=RNG.randint(400, 700))
        shift["ends"] = shift["starts"] + timedelta(hours=3)
    defects["смена дальше года вперёд"] = far_future

    # дефект: дубли «задача + время начала»
    duplicate_slots = 8
    base_id = N_SHIFTS
    # копии берём только из смен, которые не внедрены как «planned в прошлом»,
    # иначе копия добавит ещё одно такое же нарушение
    pool_shifts = [s for s in shifts if s["status"] in ("confirmed", "vacant")]
    for offset, shift in enumerate(RNG.sample(pool_shifts, duplicate_slots), start=1):
        twin = dict(shift)
        twin["id"] = uid("d", base_id + offset)
        shifts.append(twin)
        # копия смены должна получить такое же назначение, иначе появится
        # «запланированная смена без исполнителя», которой мы не внедряли
        original = next((a for a in assignments if a["shift"] == shift["id"] and a["released"] is None), None)
        if original:
            assignments.append({
                "id": uid("e", len(assignments) + 1),
                "shift": twin["id"],
                "participant": original["participant"],
                "released": None,
                "reason": None,
                "ministry": original["ministry"],
            })
    defects["дубли task_id + starts_at"] = duplicate_slots

    # дефект: пересекающиеся смены одного участника
    overlapping = 15
    by_participant: dict[str, list[dict]] = {}
    for assignment in assignments:
        shift = next((s for s in shifts if s["id"] == assignment["shift"]), None)
        if shift and assignment["released"] is None:
            by_participant.setdefault(assignment["participant"], []).append(shift)
    created = 0
    for participant_id, own in by_participant.items():
        if created >= overlapping or len(own) < 2:
            continue
        base = own[0]
        clash_start = base["starts"] + timedelta(minutes=30)
        clash_end = max(base["ends"], clash_start + timedelta(hours=1))
        clash = {
            "id": uid("f", created + 1),
            "task": base["task"],
            "starts": clash_start,
            "ends": clash_end,
            "status": "confirmed",
            "confirmed_at": clash_start - timedelta(hours=2),
            "created_by": participants[0]["id"],
        }
        shifts.append(clash)
        assignments.append({
            "id": uid("e", len(assignments) + 1),
            "shift": clash["id"],
            "participant": participant_id,
            "released": None,
            "reason": None,
            "ministry": task_ministry[base["task"]],
        })
        created += 1
    defects["пересекающиеся смены участника"] = created

    # дефект: неактивный участник с действующим назначением
    inactive_with = 5
    for assignment in assignments[:inactive_with]:
        person = next(p for p in participants if p["id"] == assignment["participant"])
        person["status"] = "inactive"
    defects["inactive с назначением"] = inactive_with

    # --- уведомления ---------------------------------------------------------
    notifications = []
    for i in range(1, 2001):
        shift = shifts[RNG.randrange(len(shifts))]
        status = RNG.choice(["queued", "sent", "sent", "delivered", "failed"])
        created = shift["starts"] - timedelta(hours=RNG.randint(1, 30))
        notifications.append({
            "id": uid("9", i),
            "shift": shift["id"],
            "participant": participants[RNG.randrange(N_PARTICIPANTS)]["id"],
            "channel": RNG.choice(CHANNELS),
            "template": RNG.choice(TEMPLATES),
            "status": status,
            "created": created,
            "sent": created + timedelta(minutes=RNG.randint(1, 20)) if status in ("sent", "delivered") else None,
            "delivered": created + timedelta(minutes=RNG.randint(21, 60)) if status == "delivered" else None,
        })

    # дефект: отправлено, но нет времени отправки
    sent_without = 25
    for notification in RNG.sample([n for n in notifications if n["status"] in ("sent", "delivered")], sent_without):
        notification["sent"] = None
    defects["sent без sent_at"] = sent_without

    # дефект: failed без повторной попытки по той же смене и шаблону
    failed_ids = [n["id"] for n in notifications if n["status"] == "failed"]
    failed_without_retry = 20
    keep = set(RNG.sample(failed_ids, min(failed_without_retry, len(failed_ids))))
    for notification in notifications:
        if notification["status"] == "failed" and notification["id"] not in keep:
            notification["status"] = "sent"
            notification["sent"] = notification["created"] + timedelta(minutes=5)
    defects["failed без повтора"] = len(keep)

    # --- журнал событий ------------------------------------------------------
    events = []
    for i in range(1, 3001):
        shift = shifts[RNG.randrange(len(shifts))]
        events.append({
            "participant": participants[RNG.randrange(N_PARTICIPANTS)]["id"],
            "type": RNG.choice(["shift_assigned", "shift_confirmed", "shift_declined", "shift_cancelled"]),
            "entity_type": "shift",
            "entity_id": shift["id"],
            "occurred": shift["starts"] - timedelta(hours=RNG.randint(1, 72)),
        })

    # дефект: событие о несуществующей смене
    orphan_events = 10
    for i in range(orphan_events):
        events.append({
            "participant": participants[i]["id"],
            "type": "shift_assigned",
            "entity_type": "shift",
            "entity_id": uid("7", i + 1),
            "occurred": now - timedelta(days=RNG.randint(1, 60)),
        })
    defects["событие о несуществующей смене"] = orphan_events

    # --- SQL ----------------------------------------------------------------
    # Перенумеровываем назначения перед выгрузкой: во время инъекции дефектов
    # id считались по-разному и могли совпасть.
    for index, assignment in enumerate(assignments, start=1):
        assignment["id"] = uid("e", index)

    lines = [
        "-- Синтетический набор для отчёта о качестве данных.",
        "-- Дефекты внедрены намеренно; перечень и количество - в ground_truth.json.",
        "BEGIN;",
        "TRUNCATE event_log, notification, shift_assignment, shift, ministry_member, ministry_task, ministry, participant_role, role, participant CASCADE;",
        "INSERT INTO role (code, name) VALUES ('participant','Участник'), ('responsible','Ответственный'), ('coordinator','Координатор');",
    ]

    for person in participants:
        phone = "NULL" if person["phone"] is None else f"'{person['phone']}'"
        lines.append(
            "INSERT INTO participant (id, full_name, email, phone, status, created_at) VALUES "
            f"('{person['id']}', '{sql_escape(person['name'])}', '{sql_escape(person['email'])}', {phone}, "
            f"'{person['status']}', '{ts(person['created'])}');"
        )

    for ministry in ministries:
        responsible = "NULL" if ministry["responsible"] is None else f"'{ministry['responsible']}'"
        lines.append(
            "INSERT INTO ministry (id, code, name, coordinator_id, responsible_id, is_active, created_at) VALUES "
            f"('{ministry['id']}', '{ministry['code']}', '{sql_escape(ministry['name'])}', "
            f"'{ministry['coordinator']}', {responsible}, {str(ministry['active']).lower()}, '{ts(now)}');"
        )

    for task in tasks:
        lines.append(
            "INSERT INTO ministry_task (id, ministry_id, code, name) VALUES "
            f"('{task['id']}', '{task['ministry']}', '{task['code']}', '{sql_escape(task['name'])}');"
        )

    for membership in memberships:
        lines.append(
            "INSERT INTO ministry_member (ministry_id, participant_id, joined_at) VALUES "
            f"('{membership['ministry']}', '{membership['participant']}', '{ts(now - timedelta(days=60))}');"
        )

    for shift in shifts:
        confirmed = "NULL" if shift["confirmed_at"] is None else f"'{ts(shift['confirmed_at'])}'"
        lines.append(
            "INSERT INTO shift (id, task_id, starts_at, ends_at, status, confirmed_at, created_by, created_at) VALUES "
            f"('{shift['id']}', '{shift['task']}', '{ts(shift['starts'])}', '{ts(shift['ends'])}', "
            f"'{shift['status']}', {confirmed}, '{shift['created_by']}', '{ts(now - timedelta(days=30))}');"
        )

    for assignment in assignments:
        released = "NULL" if assignment["released"] is None else f"'{ts(assignment['released'])}'"
        reason = "NULL" if assignment["reason"] is None else f"'{assignment['reason']}'"
        lines.append(
            "INSERT INTO shift_assignment (id, shift_id, participant_id, assigned_by, assigned_at, released_at, release_reason) VALUES "
            f"('{assignment['id']}', '{assignment['shift']}', '{assignment['participant']}', "
            f"'{participants[0]['id']}', '{ts(now - timedelta(days=14))}', {released}, {reason});"
        )

    for notification in notifications:
        sent = "NULL" if notification["sent"] is None else f"'{ts(notification['sent'])}'"
        delivered = "NULL" if notification["delivered"] is None else f"'{ts(notification['delivered'])}'"
        lines.append(
            "INSERT INTO notification (id, shift_id, participant_id, channel, template_code, escalation_level, status, created_at, sent_at, delivered_at) VALUES "
            f"('{notification['id']}', '{notification['shift']}', '{notification['participant']}', "
            f"'{notification['channel']}', '{notification['template']}', 0, '{notification['status']}', "
            f"'{ts(notification['created'])}', {sent}, {delivered});"
        )

    for event in events:
        lines.append(
            "INSERT INTO event_log (occurred_at, participant_id, event_type, entity_type, entity_id) VALUES "
            f"('{ts(event['occurred'])}', '{event['participant']}', '{event['type']}', "
            f"'{event['entity_type']}', '{event['entity_id']}');"
        )

    lines.append("COMMIT;")
    (OUT / "synthetic.sql").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")

    truth = {
        "seed": 20261207,
        "generated_at": now.isoformat(),
        "counts": {
            "participant": len(participants),
            "ministry": len(ministries),
            "ministry_task": len(tasks),
            "ministry_member": len(memberships),
            "shift": len(shifts),
            "shift_assignment": len(assignments),
            "notification": len(notifications),
            "event_log": len(events),
        },
        "injected_defects": defects,
        "prevented_by_schema": prevented_by_schema,
    }
    (OUT / "ground_truth.json").write_text(json.dumps(truth, ensure_ascii=False, indent=2) + "\n",
                                           encoding="utf-8", newline="\n")
    print("sql:", OUT / "synthetic.sql")
    print("дефектов:", len(defects), "| всего внедрено:", sum(defects.values()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
