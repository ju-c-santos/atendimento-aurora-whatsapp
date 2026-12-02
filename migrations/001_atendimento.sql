CREATE TABLE settings (
    id integer PRIMARY KEY CHECK (id = 1),
    profile jsonb NOT NULL DEFAULT '{"nome":"","descricao":"","servicos":"","precos":"","horarios":"","endereco":"","politicas":"","faq":"","tom":"cordial e objetivo"}',
    bot_enabled boolean NOT NULL DEFAULT true,
    enabled_since timestamptz,
    generation bigint NOT NULL DEFAULT 0,
    demo_seed_at timestamptz
);
INSERT INTO settings (id) VALUES (1);

CREATE TABLE contacts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    phone text NOT NULL UNIQUE,
    name text NOT NULL,
    owner text NOT NULL DEFAULT 'bot',
    reason text NOT NULL DEFAULT '',
    generation bigint NOT NULL DEFAULT 0,
    bot_since timestamptz,
    last_inbound timestamptz
);

CREATE TABLE messages (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    contact_id bigint NOT NULL REFERENCES contacts ON DELETE CASCADE,
    meta_id text UNIQUE,
    role text NOT NULL CHECK (role IN ('cliente','bot','atendente')),
    kind text NOT NULL,
    text text NOT NULL,
    at timestamptz NOT NULL,
    seen boolean NOT NULL DEFAULT true,
    status text NOT NULL,
    agent text
);
CREATE INDEX messages_contact_time ON messages (contact_id, at DESC, id DESC);
CREATE INDEX messages_retention ON messages (at);

-- Todas as consultas de conteúdo passam pela mesma janela em horas UTC.
CREATE VIEW active_messages AS
    SELECT * FROM messages WHERE at > statement_timestamp() - interval '1320 hours';

-- A fila guarda somente referências. O corpo fica exclusivamente em messages.
CREATE TABLE jobs (
    inbound_id bigint PRIMARY KEY REFERENCES messages ON DELETE CASCADE,
    contact_id bigint NOT NULL REFERENCES contacts ON DELETE CASCADE,
    global_generation bigint NOT NULL,
    contact_generation bigint NOT NULL,
    state text NOT NULL DEFAULT 'pending'
        CHECK (state IN ('pending','generating','sending')),
    token uuid,
    lease_until timestamptz,
    outbound_id bigint REFERENCES messages ON DELETE SET NULL
);
CREATE INDEX jobs_contact ON jobs(contact_id, inbound_id);

-- Recibos podem chegar antes do registro local do wamid de saída.
CREATE TABLE receipts (
    meta_id text PRIMARY KEY,
    rank smallint NOT NULL,
    at timestamptz NOT NULL
);
CREATE INDEX receipts_retention ON receipts(at);
