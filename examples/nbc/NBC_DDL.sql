-- Логическая модель данных раздела «График» приложения НБЦ.
-- СУБД: PostgreSQL 17. Скрипт идемпотентен по структуре: создаёт схему с нуля.
--
-- Соответствие БФТ v0.06:
--   * справочники служений, задач, ролей и участников - раздел «Общие сведения»;
--   * статусы смен (planned, confirmed, declined, vacant, urgent, cancelled) - сценарии 1-12;
--   * журнал событий графика - раздел «Отчётность и метрики»;
--   * уведомления и эскалация - сценарии 8, 9, 10.

BEGIN;

-- ==== Перечисления =========================================================

CREATE TYPE shift_status AS ENUM (
    'planned',    -- запланирована, исполнитель назначен
    'confirmed',  -- участник подтвердил участие
    'declined',   -- участник отказался
    'vacant',     -- смены нет исполнителя, идёт поиск замены
    'urgent',     -- вакантна, до начала осталось мало времени
    'cancelled'   -- служение или смена отменены
);

-- ==== Справочники ==========================================================

CREATE TABLE participant (
    id          uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    full_name   text        NOT NULL,
    email       text        NOT NULL UNIQUE,
    phone       text,
    status      text        NOT NULL DEFAULT 'active'
                            CHECK (status IN ('active', 'inactive')),
    created_at  timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE participant IS 'Участник - пользователь Приложения, включённый в график служений';

CREATE TABLE role (
    code text PRIMARY KEY,
    name text NOT NULL
);

COMMENT ON TABLE role IS 'Справочник ролей: participant, responsible, coordinator';

CREATE TABLE participant_role (
    participant_id uuid        NOT NULL REFERENCES participant(id) ON DELETE CASCADE,
    role_code      text        NOT NULL REFERENCES role(code),
    granted_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (participant_id, role_code)
);

COMMENT ON TABLE participant_role IS 'Роли участника: у одного участника их может быть несколько';

CREATE TABLE ministry (
    id              uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    code            text        NOT NULL UNIQUE,
    name            text        NOT NULL,
    coordinator_id  uuid        NOT NULL REFERENCES participant(id),
    responsible_id  uuid        REFERENCES participant(id),
    is_active       boolean     NOT NULL DEFAULT true,
    created_at      timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE ministry IS 'Служение. Координатор создаёт служение и назначает Ответственного';

CREATE TABLE ministry_task (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    ministry_id uuid NOT NULL REFERENCES ministry(id) ON DELETE CASCADE,
    code        text NOT NULL,
    name        text NOT NULL,
    UNIQUE (ministry_id, code)
);

COMMENT ON TABLE ministry_task IS 'Задача служения: участник назначается не на служение, а на задачу';

CREATE TABLE ministry_member (
    ministry_id    uuid        NOT NULL REFERENCES ministry(id) ON DELETE CASCADE,
    participant_id uuid        NOT NULL REFERENCES participant(id) ON DELETE CASCADE,
    joined_at      timestamptz NOT NULL DEFAULT now(),
    left_at        timestamptz,
    PRIMARY KEY (ministry_id, participant_id)
);

COMMENT ON TABLE ministry_member IS
    'Справочник участников служения. Выход из служения не удаляет запись, а проставляет left_at';

-- ==== Оперативные данные ===================================================

CREATE TABLE shift (
    id           uuid         PRIMARY KEY DEFAULT gen_random_uuid(),
    task_id      uuid         NOT NULL REFERENCES ministry_task(id),
    starts_at    timestamptz  NOT NULL,
    ends_at      timestamptz  NOT NULL,
    status       shift_status NOT NULL DEFAULT 'planned',
    confirmed_at timestamptz,
    created_by   uuid         NOT NULL REFERENCES participant(id),
    created_at   timestamptz  NOT NULL DEFAULT now(),
    CONSTRAINT shift_interval_ck CHECK (ends_at > starts_at),
    CONSTRAINT shift_confirmed_at_ck CHECK (status <> 'confirmed' OR confirmed_at IS NOT NULL)
);

COMMENT ON TABLE shift IS 'Смена. Исполнитель хранится в shift_assignment как текущее назначение';

CREATE TABLE shift_assignment (
    id             uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    shift_id       uuid        NOT NULL REFERENCES shift(id) ON DELETE CASCADE,
    participant_id uuid        NOT NULL REFERENCES participant(id),
    assigned_by    uuid        REFERENCES participant(id),
    assigned_at    timestamptz NOT NULL DEFAULT now(),
    released_at    timestamptz,
    release_reason text
);

COMMENT ON TABLE shift_assignment IS
    'История назначений на смену. Текущий исполнитель - запись с released_at IS NULL';

-- На смене не может быть двух действующих исполнителей одновременно
CREATE UNIQUE INDEX shift_one_assignee_uq
    ON shift_assignment (shift_id)
    WHERE released_at IS NULL;

CREATE INDEX shift_starts_at_idx ON shift (starts_at);
CREATE INDEX shift_assignment_participant_idx
    ON shift_assignment (participant_id)
    WHERE released_at IS NULL;

CREATE TABLE notification (
    id               uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    shift_id         uuid        REFERENCES shift(id) ON DELETE CASCADE,
    participant_id   uuid        NOT NULL REFERENCES participant(id),
    channel          text        NOT NULL
                                 CHECK (channel IN ('push', 'email', 'sms', 'telegram')),
    template_code    text        NOT NULL,
    escalation_level smallint    NOT NULL DEFAULT 0,
    status           text        NOT NULL DEFAULT 'queued'
                                 CHECK (status IN ('queued', 'sent', 'delivered', 'failed')),
    created_at       timestamptz NOT NULL DEFAULT now(),
    sent_at          timestamptz,
    delivered_at     timestamptz
);

COMMENT ON TABLE notification IS
    'Уведомление. template_code связывает запись с сценарием БФТ: '
    'shift_assigned, confirm_reminder, escalation_coordinator, shift_declined';

CREATE TABLE event_log (
    id             bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    occurred_at    timestamptz NOT NULL DEFAULT now(),
    participant_id uuid        REFERENCES participant(id),
    event_type     text        NOT NULL,
    entity_type    text        NOT NULL,
    entity_id      uuid        NOT NULL,
    payload        jsonb       NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT event_entity_type_ck
        CHECK (entity_type IN ('shift', 'ministry', 'participant'))
);

COMMENT ON TABLE event_log IS
    'Журнал событий графика. entity_type + entity_id - полиморфная ссылка на объект';

CREATE INDEX event_log_entity_idx ON event_log (entity_type, entity_id);
CREATE INDEX event_log_occurred_idx ON event_log (occurred_at);

COMMIT;
