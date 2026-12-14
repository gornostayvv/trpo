-- Расширение для генерации UUID
CREATE EXTENSION IF NOT EXISTS "pgcrypto";

-- 1. Учётные записи пользователей
CREATE TABLE IF NOT EXISTS accounts (
    account_id      UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
    email           VARCHAR(320) NOT NULL UNIQUE,
    password_hash   VARCHAR(255) NOT NULL,
    full_name       VARCHAR(200) NOT NULL CHECK (char_length(full_name) BETWEEN 1 AND 200),
    role            VARCHAR(20)  NOT NULL CHECK (role IN ('USER', 'OPERATOR', 'ADMIN')),
    email_confirmed BOOLEAN      NOT NULL DEFAULT FALSE,
    is_logged_in    BOOLEAN      NOT NULL DEFAULT FALSE,
    is_blocked      BOOLEAN      NOT NULL DEFAULT FALSE,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_accounts_email_lower
    ON accounts (LOWER(email));

-- 2. Доски задач
CREATE TABLE IF NOT EXISTS boards (
    board_id    UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
    name        VARCHAR(200) NOT NULL UNIQUE CHECK (char_length(name) BETWEEN 1 AND 200),
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

-- 3. Статусы задач в рамках конкретной доски
CREATE TABLE IF NOT EXISTS statuses (
    status_id    UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
    board_id     UUID         NOT NULL REFERENCES boards(board_id) ON DELETE CASCADE,
    name         VARCHAR(200) NOT NULL CHECK (char_length(name) BETWEEN 1 AND 200),
    is_completed BOOLEAN      NOT NULL DEFAULT FALSE,
    updated_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_statuses_board_name UNIQUE (board_id, name)
);

-- 4. Спринты в рамках конкретной доски
CREATE TABLE IF NOT EXISTS sprints (
    sprint_id   UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
    board_id    UUID         NOT NULL REFERENCES boards(board_id) ON DELETE CASCADE,
    name        VARCHAR(200) NOT NULL CHECK (char_length(name) BETWEEN 1 AND 200),
    CONSTRAINT uq_sprints_board_name UNIQUE (board_id, name)
);

-- 5. Задачи доски
CREATE TABLE IF NOT EXISTS tasks (
    task_id      UUID          PRIMARY KEY DEFAULT gen_random_uuid(),
    status_id    UUID          NOT NULL REFERENCES statuses(status_id) ON DELETE CASCADE,
    sprint_id    UUID          NULL REFERENCES sprints(sprint_id) ON DELETE SET NULL,
    assignee_id  UUID          NULL REFERENCES accounts(account_id) ON DELETE SET NULL,
    name         VARCHAR(200)  NOT NULL CHECK (char_length(name) BETWEEN 1 AND 200),
    description  VARCHAR(2000) NULL CHECK (description IS NULL OR char_length(description) <= 2000)
);

-- Индексы для ускорения выборок и проверок
CREATE INDEX IF NOT EXISTS idx_statuses_board_id ON statuses(board_id);
CREATE INDEX IF NOT EXISTS idx_sprints_board_id ON sprints(board_id);
CREATE INDEX IF NOT EXISTS idx_tasks_status_id ON tasks(status_id);
CREATE INDEX IF NOT EXISTS idx_tasks_sprint_id ON tasks(sprint_id);
CREATE INDEX IF NOT EXISTS idx_tasks_assignee_id ON tasks(assignee_id);

-- Автообновление updated_at для статусов
CREATE OR REPLACE FUNCTION set_statuses_updated_at()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    NEW.updated_at := NOW();
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_statuses_set_updated_at ON statuses;
CREATE TRIGGER trg_statuses_set_updated_at
    BEFORE UPDATE ON statuses
    FOR EACH ROW
    EXECUTE FUNCTION set_statuses_updated_at();

-- Проверка уникальности названия задачи в рамках всей доски (TASK_ALREADY_EXISTS)
CREATE OR REPLACE FUNCTION check_task_unique_name_on_board()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
DECLARE
    v_board_id UUID;
BEGIN
    SELECT s.board_id
      INTO v_board_id
      FROM statuses s
     WHERE s.status_id = NEW.status_id;

    IF v_board_id IS NULL THEN
        RAISE EXCEPTION 'Status % does not exist', NEW.status_id;
    END IF;

    IF EXISTS (
        SELECT 1
          FROM tasks t
          JOIN statuses s ON s.status_id = t.status_id
         WHERE s.board_id = v_board_id
           AND LOWER(t.name) = LOWER(NEW.name)
           AND (TG_OP = 'INSERT' OR t.task_id <> NEW.task_id)
    ) THEN
        RAISE EXCEPTION 'TASK_ALREADY_EXISTS: task "%" already exists on board %', NEW.name, v_board_id
            USING ERRCODE = '23505';
    END IF;

    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_tasks_unique_name_per_board ON tasks;
CREATE TRIGGER trg_tasks_unique_name_per_board
    BEFORE INSERT OR UPDATE OF name, status_id ON tasks
    FOR EACH ROW
    EXECUTE FUNCTION check_task_unique_name_on_board();