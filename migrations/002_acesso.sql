CREATE TABLE sessoes (
    identificador bytea PRIMARY KEY,
    expira_em timestamptz NOT NULL
);
CREATE INDEX sessoes_expiracao ON sessoes (expira_em);
CREATE TABLE tentativas_login (
    origem bytea PRIMARY KEY,
    quantidade integer NOT NULL,
    ate timestamptz NOT NULL
);
