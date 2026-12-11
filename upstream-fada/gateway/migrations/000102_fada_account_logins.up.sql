CREATE TABLE fada_account_logins (
    tenant_id UUID NOT NULL,
    user_id VARCHAR(255) NOT NULL,
    username VARCHAR(80) NOT NULL CHECK (username = lower(username)),
    password_hash TEXT NOT NULL DEFAULT '',
    failed_attempts INT NOT NULL DEFAULT 0,
    locked_until TIMESTAMPTZ,
    PRIMARY KEY (tenant_id,user_id),
    UNIQUE (tenant_id,username),
    FOREIGN KEY (tenant_id,user_id) REFERENCES tenant_users(tenant_id,user_id) ON DELETE CASCADE
);
