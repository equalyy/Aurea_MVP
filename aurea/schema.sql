-- Схема SQLite для подписок, истории платежей и служебных данных.
-- Денежные поля хранят целые копейки. Даты хранятся текстом в ISO для сравнения в запросах.

-- Подписка хранит текущую цену, исходную дату и день, до которого уже построено расписание.
CREATE TABLE IF NOT EXISTS subscriptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL CHECK (length(trim(name)) BETWEEN 1 AND 80),
    category TEXT NOT NULL CHECK (length(trim(category)) BETWEEN 1 AND 50),
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    period TEXT NOT NULL CHECK (period IN ('month', 'year')),
    first_charge_on TEXT NOT NULL,
    active INTEGER NOT NULL CHECK (active IN (0, 1)),
    generated_through TEXT,
    is_demo INTEGER NOT NULL DEFAULT 0 CHECK (is_demo IN (0, 1))
);

-- Каждый платёж хранит свою сумму отдельно от текущей цены подписки.
-- Пара подписки и даты уникальна. Только оплаченная запись содержит фактическую дату.
CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subscription_id INTEGER NOT NULL REFERENCES subscriptions (id) ON DELETE CASCADE,
    scheduled_on TEXT NOT NULL,
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    paid_on TEXT,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'paid', 'skipped')),
    CHECK ((status = 'paid' AND paid_on IS NOT NULL) OR (status != 'paid' AND paid_on IS NULL)),
    UNIQUE (subscription_id, scheduled_on)
);

-- Календарь фильтрует по плановой дате, отчёты расходов — по фактической.
CREATE INDEX IF NOT EXISTS payments_by_schedule ON payments (scheduled_on, status);
CREATE INDEX IF NOT EXISTS payments_by_actual_date ON payments (paid_on) WHERE status = 'paid';

-- Служебные маркеры используются, например, чтобы учебный набор загрузился один раз.
CREATE TABLE IF NOT EXISTS app_state (
    key TEXT NOT NULL PRIMARY KEY
);

-- Ключ обмена остаётся прежним при импорте, даже если внутренний ID в другой базе отличается.
CREATE TABLE IF NOT EXISTS subscription_keys (
    subscription_id INTEGER PRIMARY KEY REFERENCES subscriptions (id) ON DELETE CASCADE,
    transfer_key TEXT NOT NULL UNIQUE
);
