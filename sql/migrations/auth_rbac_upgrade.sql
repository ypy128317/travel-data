-- ============================================================
-- 登录与权限升级：管理员账号、导游密码、统一服务端会话
-- 适用：已经执行 auth_init.sql、guides.sql 的数据库
-- 可重复执行，不会删除业务数据
-- ============================================================

CREATE TABLE IF NOT EXISTS admin_accounts (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    username VARCHAR(64) NOT NULL,
    password_hash VARCHAR(255) NOT NULL COMMENT 'pbkdf2_sha256$salt$hash',
    display_name VARCHAR(100) NOT NULL DEFAULT '管理员',
    role_code VARCHAR(20) NOT NULL DEFAULT 'operator'
        COMMENT 'super_admin=超级管理员，operator=运营，viewer=只读',
    status_code VARCHAR(20) NOT NULL DEFAULT 'active'
        COMMENT 'active=启用，inactive=停用',
    failed_login_attempts INT NOT NULL DEFAULT 0,
    locked_until DATETIME NULL,
    last_login_at DATETIME NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    UNIQUE KEY uk_admin_accounts_username (username),
    KEY idx_admin_accounts_status (status_code)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '运营后台账号';

CREATE TABLE IF NOT EXISTS auth_sessions (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    token_hash CHAR(64) NOT NULL COMMENT 'SHA-256(token)，数据库不保存原始令牌',
    subject_type VARCHAR(20) NOT NULL COMMENT 'admin/guide',
    subject_id BIGINT UNSIGNED NOT NULL,
    expires_at DATETIME NOT NULL,
    revoked_at DATETIME NULL,
    last_seen_at DATETIME NULL,
    user_agent VARCHAR(500) NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uk_auth_sessions_token (token_hash),
    KEY idx_auth_sessions_subject (subject_type, subject_id, expires_at),
    KEY idx_auth_sessions_expiry (expires_at, revoked_at)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '管理员与导游服务端会话';

CREATE TABLE IF NOT EXISTS auth_login_audit (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    subject_type VARCHAR(20) NOT NULL,
    identifier VARCHAR(100) NOT NULL,
    success TINYINT(1) NOT NULL,
    reason VARCHAR(255) NULL,
    user_agent VARCHAR(500) NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    KEY idx_auth_login_audit_identifier (subject_type, identifier, created_at),
    KEY idx_auth_login_audit_success (success, created_at)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '登录审计日志';

DELIMITER $$
DROP PROCEDURE IF EXISTS add_guide_auth_column$$
CREATE PROCEDURE add_guide_auth_column(
    IN p_column_name VARCHAR(64),
    IN p_column_ddl VARCHAR(500)
)
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME = 'guides'
          AND COLUMN_NAME = p_column_name
    ) THEN
        SET @guide_auth_ddl = CONCAT(
            'ALTER TABLE guides ADD COLUMN ',
            p_column_name,
            ' ',
            p_column_ddl
        );
        PREPARE guide_auth_stmt FROM @guide_auth_ddl;
        EXECUTE guide_auth_stmt;
        DEALLOCATE PREPARE guide_auth_stmt;
    END IF;
END$$
DELIMITER ;

CALL add_guide_auth_column(
    'password_hash',
    'VARCHAR(255) NULL COMMENT ''pbkdf2_sha256$salt$hash'''
);
CALL add_guide_auth_column(
    'failed_login_attempts',
    'INT NOT NULL DEFAULT 0'
);
CALL add_guide_auth_column(
    'locked_until',
    'DATETIME NULL'
);
CALL add_guide_auth_column(
    'last_login_at',
    'DATETIME NULL'
);

DROP PROCEDURE IF EXISTS add_guide_auth_column;

-- 初始演示密码 123456，与现有用户演示密码使用相同 PBKDF2 格式。
-- 登录后应在导游工作台修改个人密码。
UPDATE guides
SET password_hash = 'pbkdf2_sha256$yunyou_demo_salt$8e133fab7cfdde0d336a950f310a7012a30a457f4af4037e46b6988156d07ffa'
WHERE password_hash IS NULL OR password_hash = '';

-- 初始管理员 admin / 123456。正式环境请登录后立即修改密码。
INSERT IGNORE INTO admin_accounts (
    username, password_hash, display_name, role_code, status_code
) VALUES (
    'admin',
    'pbkdf2_sha256$yunyou_demo_salt$8e133fab7cfdde0d336a950f310a7012a30a457f4af4037e46b6988156d07ffa',
    '系统管理员',
    'super_admin',
    'active'
);
