"""Проверки качества данных на pandas.

Те же двадцать проверок, что в queries.sql, но через DataFrame: артефакт должен
работать и без SQL-навыка, и показывать, что данные можно проверить pandas.

Вход: CSV в data/ (выгружаются из PostgreSQL).
Выход: dq_results.csv (таблица метрик) и краткая сводка в консоль.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
NOW = pd.Timestamp("2026-12-07 12:00:00+03:00")

GROUPS = {
    "P": "Полнота",
    "U": "Уникальность",
    "C": "Согласованность статусов",
    "R": "Ссылочная целостность",
    "D": "Диапазоны и даты",
    "B": "Бизнес-правила",
}


def load() -> dict[str, pd.DataFrame]:
    frames = {}
    for name in ("participant", "ministry", "ministry_task", "ministry_member",
                 "shift", "shift_assignment", "notification", "event_log"):
        frame = pd.read_csv(DATA / f"{name}.csv")
        for column in ("created_at", "grantaed_at", "granted_at", "joined_at", "left_at",
                       "starts_at", "ends_at", "confirmed_at", "assigned_at", "released_at",
                       "sent_at", "delivered_at", "occurred_at"):
            if column in frame.columns:
                frame[column] = pd.to_datetime(frame[column], utc=True, errors="coerce")
        if "status" in frame.columns:
            frame["status"] = frame["status"].astype("string")
        for column in ("is_active",):
            if column in frame.columns:
                frame[column] = frame[column].astype(str).str.lower().eq("true")
        frames[name] = frame
    return frames


def result(check_id: str, name: str, value: int, denominator: int, sample: pd.Series | None = None) -> dict:
    pct = round(100.0 * value / denominator, 1) if denominator else 0.0
    return {
        "check_id": check_id,
        "group": GROUPS[check_id[0]],
        "check": name,
        "value": value,
        "denominator": denominator,
        "pct": pct,
        "sample_ids": "; ".join(str(item) for item in (sample.head(5) if sample is not None else [])),
    }


def main() -> int:
    f = load()
    participant, ministry = f["participant"], f["ministry"]
    shifts, assignments = f["shift"], f["shift_assignment"]
    notification, events = f["notification"], f["event_log"]
    tasks, members = f["ministry_task"], f["ministry_member"]

    active_assignments = assignments[assignments["released_at"].isna()]
    shift_ministry = shifts.merge(tasks[["id", "ministry_id"]], left_on="task_id", right_on="id",
                                  suffixes=("", "_task"))
    active_members = members[members["left_at"].isna()]

    rows: list[dict] = []

    # 1. Полнота
    nulls = participant[participant["phone"].isna()]
    rows.append(result("P1", "Пустой телефон участника", len(nulls), len(participant), nulls["id"]))

    no_resp = ministry[ministry["responsible_id"].isna()]
    rows.append(result("P2", "Служение без ответственного", len(no_resp), len(ministry), no_resp["id"]))

    confirmed_no_date = shifts[(shifts["status"] == "confirmed") & shifts["confirmed_at"].isna()]
    rows.append(result("P3", "Подтверждённая смена без времени подтверждения",
                       len(confirmed_no_date), len(shifts), confirmed_no_date["id"]))

    sent = notification[notification["status"].isin(["sent", "delivered"])]
    sent_no_date = sent[sent["sent_at"].isna()]
    rows.append(result("P4", "Отправленное уведомление без времени отправки",
                       len(sent_no_date), len(sent), sent_no_date["id"]))

    # 2. Уникальность
    email_keys = participant["email"].str.lower()
    dup_emails = email_keys[email_keys.duplicated(keep=False)]
    rows.append(result("U1", "Дубли почты без учёта регистра", dup_emails.nunique(),
                       len(participant), dup_emails.drop_duplicates()))

    dup_slots = shifts[shifts.duplicated(subset=["task_id", "starts_at"], keep=False)]
    rows.append(result("U2", "Дубли «задача + время начала»", dup_slots["task_id"].nunique(),
                       len(shifts), dup_slots["id"]))

    two_active = active_assignments.groupby("shift_id").size()
    two_active = two_active[two_active > 1]
    rows.append(result("U3", "Два действующих назначения на смену", len(two_active),
                       len(active_assignments), two_active.index.to_series()))

    # 3. Согласованность статусов
    busy_shifts = set(active_assignments["shift_id"])
    vacant_with = shifts[(shifts["status"].isin(["vacant", "urgent"])) & shifts["id"].isin(busy_shifts)]
    rows.append(result("C1", "Вакантная смена с действующим исполнителем", len(vacant_with),
                       len(shifts), vacant_with["id"]))

    planned = shifts[shifts["status"] == "planned"]
    planned_without = planned[~planned["id"].isin(busy_shifts)]
    rows.append(result("C2", "Запланированная смена без исполнителя", len(planned_without),
                       len(planned), planned_without["id"]))

    cancelled_with = shifts[(shifts["status"] == "cancelled") & shifts["id"].isin(busy_shifts)]
    rows.append(result("C3", "Отменённая смена с действующим исполнителем", len(cancelled_with),
                       len(shifts), cancelled_with["id"]))

    # 4. Ссылочная целостность
    membership_pairs = set(zip(active_members["ministry_id"], active_members["participant_id"]))
    joined = active_assignments.merge(shift_ministry[["id", "ministry_id"]], left_on="shift_id",
                                      right_on="id", suffixes=("", "_shift"))
    outside = joined[[(m, p) not in membership_pairs for m, p in
                      zip(joined["ministry_id"], joined["participant_id"])]]
    rows.append(result("R1", "Исполнитель вне справочника служения", len(outside),
                       len(active_assignments), outside["shift_id"]))

    inactive = participant[participant["status"] == "inactive"]["id"]
    inactive_busy = active_assignments[active_assignments["participant_id"].isin(inactive)]
    rows.append(result("R2", "Назначение на неактивного участника", len(inactive_busy),
                       len(active_assignments), inactive_busy["shift_id"]))

    ministries_with_members = set(active_members["ministry_id"])
    empty_ministries = ministry[(ministry["is_active"]) & (~ministry["id"].isin(ministries_with_members))]
    rows.append(result("R3", "Активное служение без участников", len(empty_ministries),
                       len(ministry), empty_ministries["id"]))

    # 5. Диапазоны и даты
    duration = shifts["ends_at"] - shifts["starts_at"]
    strange = shifts[(duration > pd.Timedelta(hours=12)) | (duration < pd.Timedelta(minutes=30))]
    rows.append(result("D1", "Смена длиннее 12 часов или короче 30 минут", len(strange),
                       len(shifts), strange["id"]))

    planned_past = shifts[(shifts["status"] == "planned") & (shifts["starts_at"] < NOW)]
    rows.append(result("D2", "Запланированная смена в прошлом", len(planned_past),
                       len(planned), planned_past["id"]))

    far_future = shifts[shifts["starts_at"] > NOW + pd.Timedelta(days=365)]
    rows.append(result("D3", "Смена дальше года вперёд", len(far_future), len(shifts), far_future["id"]))

    # 6. Бизнес-правила
    pairs = active_assignments.merge(shift_ministry[["id", "starts_at", "ends_at"]],
                                     left_on="shift_id", right_on="id", suffixes=("", "_shift"))
    left = pairs[["participant_id", "shift_id", "starts_at", "ends_at"]].rename(
        columns={"shift_id": "shift_b", "starts_at": "start_b", "ends_at": "end_b"})
    overlaps = pairs.merge(left, on="participant_id")
    overlaps = overlaps[
        (overlaps["shift_id"] < overlaps["shift_b"])
        & (overlaps["starts_at"] < overlaps["end_b"])
        & (overlaps["start_b"] < overlaps["ends_at"])
    ]
    rows.append(result("B1", "Пересекающиеся смены одного участника", len(overlaps),
                       len(active_assignments), overlaps["shift_id"]))

    coordinators = set(participant["id"])
    broken_ministry = ministry[ministry["is_active"] & (~ministry["coordinator_id"].isin(coordinators))]
    rows.append(result("B2", "Активное служение без координатора", len(broken_ministry),
                       len(ministry), broken_ministry["id"]))

    failed = notification[notification["status"] == "failed"]
    retry_keys = set(zip(notification["shift_id"], notification["template_code"],
                         notification["created_at"]))
    no_retry = failed[[
        not any((shift_id == other_shift) and (template == other_template) and (created < other_created)
                for other_shift, other_template, other_created in retry_keys)
        for shift_id, template, created in zip(failed["shift_id"], failed["template_code"], failed["created_at"])
    ]]
    rows.append(result("B3", "Провалившееся уведомление без повторной попытки", len(no_retry),
                       len(failed) or 1, no_retry["id"]))

    shift_events = events[events["entity_type"] == "shift"]
    known = set(shifts["id"])
    orphans = shift_events[~shift_events["entity_id"].isin(known)]
    rows.append(result("B4", "Событие о несуществующей смене", len(orphans),
                       len(shift_events), orphans["id"]))

    table = pd.DataFrame(rows)
    table["verdict"] = table["pct"].map(lambda value: "ок" if value == 0 else "проблема")
    table.to_csv(HERE / "dq_results.csv", index=False, encoding="utf-8")

    print("Проверок: ", len(table))
    print("Найдено нарушений: ", int(table["value"].sum()))
    print()
    print(table[["group", "check", "value", "denominator", "pct"]].to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
