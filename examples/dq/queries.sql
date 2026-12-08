-- Проверки качества данных: раздел «График» приложения НБЦ.
-- Запуск: psql -f queries.sql (перед запуском выставить search_path на схему с таблицами).
-- Каждая проверка возвращает строки-проблемы: пустой результат = нарушений нет.
-- Рядом с каждой проверкой - что она доказывает и как читать результат.

\echo '=== 1. Полнота: пустые значения в обязательных по смыслу полях ==='

-- 1.1 Телефон участника: без него не работает SMS-канал уведомлений.
SELECT
    'participant.phone' AS check_name,
    count(*) FILTER (WHERE phone IS NULL)                       AS nulls,
    count(*)                                                    AS total,
    round(100.0 * count(*) FILTER (WHERE phone IS NULL) / count(*), 1) AS nulls_pct
FROM participant;

-- 1.2 Ответственный у служения: без него некому эскалировать (сценарии 8, 9, 10).
SELECT
    'ministry.responsible_id' AS check_name,
    count(*) FILTER (WHERE responsible_id IS NULL)              AS nulls,
    count(*)                                                    AS total,
    round(100.0 * count(*) FILTER (WHERE responsible_id IS NULL) / count(*), 1) AS nulls_pct
FROM ministry;

-- 1.3 Подтверждённая смена без времени подтверждения - нарушение бизнес-правила.
SELECT 'shift.confirmed_at' AS check_name, count(*) AS violations
FROM shift
WHERE status = 'confirmed' AND confirmed_at IS NULL;

-- 1.4 Отправленное уведомление без времени отправки.
SELECT 'notification.sent_at' AS check_name, count(*) AS violations
FROM notification
WHERE status IN ('sent', 'delivered') AND sent_at IS NULL;

\echo '=== 2. Уникальность: дубли и повторы ==='

-- 2.1 Дубли почты без учёта регистра (уникальный индекс регистрозависим).
SELECT lower(email) AS email, count(*) AS copies
FROM participant
GROUP BY lower(email)
HAVING count(*) > 1;

-- 2.2 Одна задача в одно и то же время: два раза поставлена одна смена.
SELECT task_id, starts_at, count(*) AS shifts
FROM shift
GROUP BY task_id, starts_at
HAVING count(*) > 1
ORDER BY shifts DESC;

-- 2.3 Два действующих назначения на смену (индекс не должен давать, проверяем факт).
SELECT shift_id, count(*) AS active_assignments
FROM shift_assignment
WHERE released_at IS NULL
GROUP BY shift_id
HAVING count(*) > 1;

\echo '=== 3. Согласованность статусов и назначений ==='

-- 3.1 Вакантная смена, у которой есть действующий исполнитель.
SELECT s.id, s.status, s.starts_at
FROM shift s
JOIN shift_assignment a ON a.shift_id = s.id AND a.released_at IS NULL
WHERE s.status IN ('vacant', 'urgent')
ORDER BY s.starts_at;

-- 3.2 Запланированная смена без исполнителя: должна быть в статусе vacant.
SELECT s.id, s.status, s.starts_at
FROM shift s
LEFT JOIN shift_assignment a ON a.shift_id = s.id AND a.released_at IS NULL
WHERE s.status = 'planned' AND a.id IS NULL
ORDER BY s.starts_at;

-- 3.3 Отменённая смена с действующим назначением.
SELECT s.id, s.status, a.participant_id
FROM shift s
JOIN shift_assignment a ON a.shift_id = s.id AND a.released_at IS NULL
WHERE s.status = 'cancelled';

\echo '=== 4. Ссылочная целостность по смыслу ==='

-- 4.1 Исполнитель смены не входит в справочник участников этого служения.
SELECT sa.shift_id, sa.participant_id, mt.ministry_id
FROM shift_assignment sa
JOIN shift s         ON s.id = sa.shift_id
JOIN ministry_task mt ON mt.id = s.task_id
LEFT JOIN ministry_member mm
       ON mm.ministry_id = mt.ministry_id
      AND mm.participant_id = sa.participant_id
      AND mm.left_at IS NULL
WHERE sa.released_at IS NULL AND mm.participant_id IS NULL;

-- 4.2 Смена стоит на неактивном участнике.
SELECT sa.shift_id, p.full_name, p.status
FROM shift_assignment sa
JOIN participant p ON p.id = sa.participant_id
WHERE sa.released_at IS NULL AND p.status = 'inactive';

-- 4.3 Служение без единого участника в справочнике.
SELECT m.id, m.code, m.name
FROM ministry m
LEFT JOIN ministry_member mm ON mm.ministry_id = m.id AND mm.left_at IS NULL
WHERE m.is_active AND mm.participant_id IS NULL;

\echo '=== 5. Диапазоны и даты ==='

-- 5.1 Смена длиннее 12 часов или короче 30 минут: повод проверить данные.
SELECT id, starts_at, ends_at, ends_at - starts_at AS duration
FROM shift
WHERE ends_at - starts_at > interval '12 hours'
   OR ends_at - starts_at < interval '30 minutes';

-- 5.2 Смена в прошлом, но статус всё ещё planned.
SELECT id, status, starts_at
FROM shift
WHERE status = 'planned' AND starts_at < now()
ORDER BY starts_at;

-- 5.3 Смены, поставленные более чем за год вперёд: типичный признак опечатки в дате.
SELECT id, starts_at
FROM shift
WHERE starts_at > now() + interval '1 year';

\echo '=== 6. Бизнес-правила графика ==='

-- 6.1 Пересекающиеся смены одного участника: физически не может быть на двух сразу.
SELECT a1.participant_id,
       s1.id AS shift_a, s1.starts_at AS a_start, s1.ends_at AS a_end,
       s2.id AS shift_b, s2.starts_at AS b_start, s2.ends_at AS b_end
FROM shift_assignment a1
JOIN shift s1 ON s1.id = a1.shift_id
JOIN shift_assignment a2
     ON a2.participant_id = a1.participant_id
    AND a2.released_at IS NULL
    AND a2.shift_id <> a1.shift_id
JOIN shift s2 ON s2.id = a2.shift_id
WHERE a1.released_at IS NULL
  AND s1.starts_at < s2.ends_at
  AND s2.starts_at < s1.ends_at
  AND s1.id < s2.id
ORDER BY a1.participant_id, s1.starts_at;

-- 6.2 Активное служение без координатора (обязательное поле по модели, проверка по смыслу).
SELECT m.id, m.code
FROM ministry m
LEFT JOIN participant p ON p.id = m.coordinator_id
WHERE m.is_active AND p.id IS NULL;

-- 6.3 Уведомления в статусе failed без повторной попытки на ту же смену.
SELECT n1.id, n1.shift_id, n1.template_code, n1.created_at
FROM notification n1
WHERE n1.status = 'failed'
  AND NOT EXISTS (
      SELECT 1 FROM notification n2
      WHERE n2.shift_id = n1.shift_id
        AND n2.template_code = n1.template_code
        AND n2.created_at > n1.created_at
  )
ORDER BY n1.created_at;

-- 6.4 Журнал событий: записи о сменах, которых нет в таблице смен.
SELECT el.id, el.entity_id, el.occurred_at
FROM event_log el
WHERE el.entity_type = 'shift'
  AND NOT EXISTS (SELECT 1 FROM shift s WHERE s.id = el.entity_id);

\echo '=== Сводка по объёму данных ==='

SELECT 'participant' AS table_name, count(*) FROM participant
UNION ALL SELECT 'ministry', count(*) FROM ministry
UNION ALL SELECT 'ministry_member', count(*) FROM ministry_member
UNION ALL SELECT 'shift', count(*) FROM shift
UNION ALL SELECT 'shift_assignment', count(*) FROM shift_assignment
UNION ALL SELECT 'notification', count(*) FROM notification
UNION ALL SELECT 'event_log', count(*) FROM event_log;
