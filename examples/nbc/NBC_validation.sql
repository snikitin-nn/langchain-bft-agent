-- Запросы проверки данных для раздела «График».
-- Назначение: валидация интеграций, сверка данных и метрики из раздела БФТ
-- «Отчётность и метрики». Все запросы проходят на PostgreSQL 17 (проверено).
--
-- Период задан литералами для наглядности. В коде вместо литералов - параметры
-- ($1, $2) или именованные параметры слоя доступа к данным.

-- ===========================================================================
-- Q1. Доля подтверждённых смен по служениям за период (метрика БФТ)
-- ===========================================================================
SELECT m.name                                              AS ministry,
       COUNT(*)                                            AS shifts_total,
       COUNT(*) FILTER (WHERE s.status = 'confirmed')       AS confirmed,
       ROUND(100.0 * COUNT(*) FILTER (WHERE s.status = 'confirmed')
             / COUNT(*), 1)                                AS confirmed_pct
FROM shift s
         JOIN ministry_task t ON t.id = s.task_id
         JOIN ministry m ON m.id = t.ministry_id
WHERE s.starts_at >= TIMESTAMPTZ '2026-11-01 00:00:00+03'
  AND s.starts_at < TIMESTAMPTZ '2026-12-01 00:00:00+03'
  AND s.status <> 'cancelled'
GROUP BY m.name
ORDER BY confirmed_pct DESC, m.name;

-- ===========================================================================
-- Q2. Конфликт смен у одного участника: пересечение интервалов
-- Проверяет требование US-3 «Контроль заполнения графика»
-- ===========================================================================
SELECT p.full_name                       AS participant,
       s1.id                             AS shift_a,
       s1.starts_at                      AS a_starts,
       s1.ends_at                        AS a_ends,
       m1.name                           AS ministry_a,
       s2.id                             AS shift_b,
       s2.starts_at                      AS b_starts,
       s2.ends_at                        AS b_ends,
       m2.name                           AS ministry_b
FROM shift_assignment a1
         JOIN shift s1 ON s1.id = a1.shift_id
         JOIN ministry_task t1 ON t1.id = s1.task_id
         JOIN ministry m1 ON m1.id = t1.ministry_id
         JOIN participant p ON p.id = a1.participant_id
         JOIN shift_assignment a2 ON a2.participant_id = a1.participant_id
                                     AND a2.shift_id > a1.shift_id
                                     AND a2.released_at IS NULL
         JOIN shift s2 ON s2.id = a2.shift_id
         JOIN ministry_task t2 ON t2.id = s2.task_id
         JOIN ministry m2 ON m2.id = t2.ministry_id
WHERE a1.released_at IS NULL
  AND s1.status <> 'cancelled'
  AND s2.status <> 'cancelled'
  AND s1.starts_at < s2.ends_at
  AND s2.starts_at < s1.ends_at
ORDER BY p.full_name, s1.starts_at;

-- ===========================================================================
-- Q3. Вакантные и срочные смены, по которым не было эскалации Координатору
-- Сценарии 8, 9, 10: если замена не найдена, Координатор должен узнать
-- ===========================================================================
SELECT s.id            AS shift_id,
       m.name          AS ministry,
       t.name          AS task,
       s.status,
       s.starts_at,
       s.starts_at - now() AS time_left
FROM shift s
         JOIN ministry_task t ON t.id = s.task_id
         JOIN ministry m ON m.id = t.ministry_id
WHERE s.status IN ('vacant', 'urgent')
  AND s.starts_at > now()
  AND NOT EXISTS (SELECT 1
                  FROM notification n
                  WHERE n.shift_id = s.id
                    AND n.template_code = 'escalation_coordinator')
ORDER BY s.starts_at;

-- ===========================================================================
-- Q4. Сверка журнала событий со статусом смены (контроль целостности)
-- Возвращает пустой набор, если журнал и статусы согласованы
-- ===========================================================================
WITH confirm_events AS (SELECT entity_id AS shift_id,
                               COUNT(*)  AS events
                        FROM event_log
                        WHERE event_type = 'shift_confirmed'
                          AND entity_type = 'shift'
                        GROUP BY entity_id)
SELECT s.id                                                AS shift_id,
       s.status,
       s.confirmed_at,
       COALESCE(e.events, 0)                               AS confirm_events,
       CASE
           WHEN s.status = 'confirmed' AND COALESCE(e.events, 0) = 0
               THEN 'нет события при статусе confirmed'
           ELSE 'есть событие при статусе, отличном от confirmed'
           END                                             AS problem
FROM shift s
         LEFT JOIN confirm_events e ON e.shift_id = s.id
WHERE (s.status = 'confirmed' AND COALESCE(e.events, 0) = 0)
   OR (s.status <> 'confirmed' AND COALESCE(e.events, 0) > 0)
ORDER BY s.starts_at;

-- ===========================================================================
-- Q5. Нагрузка участников за период с учётом всех служений
-- ===========================================================================
SELECT p.full_name,
       COUNT(DISTINCT m.id)                                       AS ministries,
       COUNT(*)                                                   AS shifts,
       SUM(s.ends_at - s.starts_at)                               AS total_time
FROM shift_assignment a
         JOIN shift s ON s.id = a.shift_id
         JOIN ministry_task t ON t.id = s.task_id
         JOIN ministry m ON m.id = t.ministry_id
         JOIN participant p ON p.id = a.participant_id
WHERE a.released_at IS NULL
  AND s.status IN ('planned', 'confirmed', 'urgent')
  AND s.starts_at >= TIMESTAMPTZ '2026-11-01 00:00:00+03'
  AND s.starts_at < TIMESTAMPTZ '2027-01-01 00:00:00+03'
GROUP BY p.full_name
ORDER BY shifts DESC, p.full_name;

-- ===========================================================================
-- Q6. Кандидаты на замену для конкретной смены
-- Участники справочника служения без конфликта по времени, с текущей загрузкой.
-- Параметр: идентификатор смены, ниже подставлен литерал.
-- ===========================================================================
SELECT p.full_name,
       (SELECT COUNT(*)
        FROM shift_assignment a
        WHERE a.participant_id = p.id
          AND a.released_at IS NULL)                              AS current_load
FROM ministry_member mm
         JOIN participant p ON p.id = mm.participant_id
         JOIN shift target ON target.id = 'd0000000-0000-4000-8000-000000000005'
         JOIN ministry_task tt ON tt.id = target.task_id
WHERE mm.ministry_id = tt.ministry_id
  AND mm.left_at IS NULL
  AND p.status = 'active'
  AND NOT EXISTS (SELECT 1
                  FROM shift_assignment a2
                           JOIN shift s2 ON s2.id = a2.shift_id
                  WHERE a2.participant_id = p.id
                    AND a2.released_at IS NULL
                    AND s2.status <> 'cancelled'
                    AND s2.starts_at < target.ends_at
                    AND target.starts_at < s2.ends_at)
ORDER BY current_load, p.full_name;

-- ===========================================================================
-- Q7. Среднее время до подтверждения смены по служениям за период
-- ===========================================================================
SELECT m.name                                                              AS ministry,
       COUNT(*)                                                            AS confirmed,
       ROUND(AVG(EXTRACT(EPOCH FROM (s.confirmed_at - s.created_at)) / 3600)
             ::numeric, 1)                                                 AS avg_hours_to_confirm
FROM shift s
         JOIN ministry_task t ON t.id = s.task_id
         JOIN ministry m ON m.id = t.ministry_id
WHERE s.confirmed_at IS NOT NULL
  AND s.created_at >= TIMESTAMPTZ '2026-11-01 00:00:00+03'
GROUP BY m.name
ORDER BY avg_hours_to_confirm;
