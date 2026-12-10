-- ============================================================================
-- TicketWar – Database Initialization Script (Microservices Schema)
-- Sesuai Dokumen Bab 1.4, Bab 2.2 (Sharding) & Bab 3.1 (No Cross-Domain FK)
-- ============================================================================

BEGIN;

-- 1. Reference Table: Users (Auth & Identity Context)
CREATE TABLE IF NOT EXISTS users (
    id            SERIAL       PRIMARY KEY,
    username      VARCHAR(50)  UNIQUE NOT NULL,
    email         VARCHAR(120) UNIQUE NOT NULL,
    password_hash TEXT         NOT NULL,
    role          VARCHAR(20)  NOT NULL DEFAULT 'customer'
                  CHECK (role IN ('customer', 'eo', 'admin')),
    is_active     BOOLEAN      NOT NULL DEFAULT TRUE,
    created_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

-- 2. Reference Table: Concerts (Event Catalog Context)
-- Catatan Microservices (Bab 1.4): FK lintas domain dilepas agar tidak saling mengunci.
CREATE TABLE IF NOT EXISTS concerts (
    id            SERIAL       PRIMARY KEY,
    organizer_id  INTEGER      NOT NULL,
    title         VARCHAR(200) NOT NULL,
    artist        VARCHAR(200) NOT NULL,
    venue         VARCHAR(200) NOT NULL,
    concert_date  TIMESTAMPTZ  NOT NULL,
    status        VARCHAR(20)  NOT NULL DEFAULT 'published'
                  CHECK (status IN ('draft', 'published', 'cancelled', 'completed'))
);

-- 3. Ticket Categories (Event Catalog Context)
CREATE TABLE IF NOT EXISTS ticket_categories (
    id              SERIAL         PRIMARY KEY,
    concert_id      INTEGER        NOT NULL,
    category_name   VARCHAR(100)   NOT NULL,
    price           NUMERIC(12,2)  NOT NULL,
    total_quota     INTEGER        NOT NULL,
    available_quota INTEGER        NOT NULL
);

-- 4. Orders (Order Ingestion & Allocation Context – sharded by concert_id)
CREATE TABLE IF NOT EXISTS orders (
    id              SERIAL         PRIMARY KEY,
    invoice_number  VARCHAR(60)    UNIQUE NOT NULL,
    user_id         INTEGER        NOT NULL,
    concert_id      INTEGER        NOT NULL DEFAULT 1,
    category_id     INTEGER        NOT NULL,
    category_name   VARCHAR(100)   NOT NULL DEFAULT '',
    price           NUMERIC(12,2)  NOT NULL DEFAULT 0,
    quantity        INTEGER        NOT NULL,
    total_amount    NUMERIC(14,2)  NOT NULL,
    payment_status  VARCHAR(20)    NOT NULL DEFAULT 'pending'
                    CHECK (payment_status IN ('pending', 'paid', 'failed')),
    shard_id        VARCHAR(30)    NOT NULL DEFAULT 'shard_1',
    created_at      TIMESTAMPTZ    NOT NULL DEFAULT NOW()
);

-- 5. Tickets (Ticket & Audit Context – sharded by concert_id)
CREATE TABLE IF NOT EXISTS tickets (
    id              SERIAL       PRIMARY KEY,
    order_id        INTEGER,
    invoice_number  VARCHAR(60)  NOT NULL DEFAULT '',
    user_id         INTEGER      NOT NULL DEFAULT 0,
    concert_id      INTEGER      NOT NULL DEFAULT 1,
    seat_number     VARCHAR(30)  NOT NULL,
    ticket_code     VARCHAR(60)  UNIQUE NOT NULL,
    is_used         BOOLEAN      NOT NULL DEFAULT FALSE,
    is_deleted      BOOLEAN      NOT NULL DEFAULT FALSE,
    shard_id        VARCHAR(30)  NOT NULL DEFAULT 'shard_1',
    issued_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

-- 6. Audit Logs (Ticket & Audit Context)
CREATE TABLE IF NOT EXISTS audit_logs (
    id          SERIAL       PRIMARY KEY,
    user_id     INTEGER,
    action      VARCHAR(100) NOT NULL,
    table_name  VARCHAR(100),
    record_id   INTEGER,
    ip_address  VARCHAR(45),
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

-- Indexes
CREATE INDEX IF NOT EXISTS idx_orders_invoice_number ON orders (invoice_number);
CREATE INDEX IF NOT EXISTS idx_orders_user_id ON orders (user_id);
CREATE INDEX IF NOT EXISTS idx_orders_concert_id ON orders (concert_id);
CREATE INDEX IF NOT EXISTS idx_tickets_ticket_code ON tickets (ticket_code);
CREATE INDEX IF NOT EXISTS idx_tickets_invoice_number ON tickets (invoice_number);

-- Seed Users (bcrypt cost 12: admin123, eo123, user123)
INSERT INTO users (username, email, password_hash, role) VALUES
    ('admin', 'admin@ticketwar.id', '$2b$12$fHKjpGJuqJefYiYrv5Qs2uoYucnrIqBaFYKAx4NoYgwdpi/EG4zVq', 'admin'),
    ('eo_coldplay', 'eo@ticketwar.id', '$2b$12$D9qATXt9QhAny6DMsvRZ3O2WOpKgydv2QD0mBwYUO8/KGvMsXYy3i', 'eo'),
    ('johndoe', 'johndoe@email.com', '$2b$12$8ssOkbmH3cnuKOBUI/.RzOd2OPY/Ugs6591j9Wqtb1SBV89uVitLK', 'customer')
ON CONFLICT DO NOTHING;

-- Seed 2 Concerts: ID 1 (Ganjil -> Shard 1), ID 2 (Genap -> Shard 2) per Doc Bab 2.2
INSERT INTO concerts (organizer_id, title, artist, venue, concert_date, status) VALUES
    (2, 'Coldplay Music of the Spheres', 'Coldplay', 'Gelora Bung Karno Stadium, Jakarta', '2026-11-15 19:00:00+07', 'published'),
    (2, 'Taylor Swift The Eras Tour', 'Taylor Swift', 'Jakarta International Stadium, Jakarta', '2026-12-20 19:30:00+07', 'published')
ON CONFLICT DO NOTHING;

-- Seed Ticket Categories
INSERT INTO ticket_categories (concert_id, category_name, price, total_quota, available_quota) VALUES
    (1, 'CAT 1', 1500000.00, 100, 100),
    (1, 'VIP', 3500000.00, 50, 50),
    (2, 'FESTIVAL A', 1800000.00, 100, 100),
    (2, 'VVIP FLOOR', 4200000.00, 50, 50)
ON CONFLICT DO NOTHING;

COMMIT;
