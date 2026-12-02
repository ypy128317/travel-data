-- ============================================================
-- 登录注册功能 · 数据库变更（Navicat 可直接执行，可重复执行）
-- 1) users 表加密码哈希字段（格式 pbkdf2_sha256$salt$hash）
-- 2) 新建 user_sessions 会话表（token -> user_id）
-- 3) 给现有演示用户设置统一初始密码 123456
-- ============================================================

-- 1) 密码哈希字段（MySQL 不支持 IF NOT EXISTS，用 information_schema 判断）
SET @col_exists = (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='users' AND COLUMN_NAME='password_hash');
SET @sql = IF(@col_exists=0,
  'ALTER TABLE users ADD COLUMN password_hash VARCHAR(255) NULL COMMENT ''pbkdf2_sha256$salt$hash'' AFTER email',
  'SELECT 1');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- 2) 会话表
CREATE TABLE IF NOT EXISTS user_sessions (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  token VARCHAR(128) NOT NULL UNIQUE COMMENT '登录令牌（secrets.token_urlsafe）',
  user_id BIGINT UNSIGNED NOT NULL,
  expires_at DATETIME NOT NULL COMMENT '过期时间',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX idx_user_id (user_id),
  INDEX idx_expires (expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='登录会话';

-- 3) 现有种子用户初始密码统一设为 123456（固定盐 yunyou_demo_salt，120000 轮）
--    仅对还没有密码哈希的用户设置，避免覆盖用户自己注册/修改的密码。
UPDATE users
SET password_hash = 'pbkdf2_sha256$yunyou_demo_salt$8e133fab7cfdde0d336a950f310a7012a30a457f4af4037e46b6988156d07ffa'
WHERE password_hash IS NULL OR password_hash = '';

-- ============================================================
-- 验证
-- DESC users;
-- SHOW TABLES LIKE 'user_sessions';
-- SELECT id, nickname, LEFT(password_hash,30) ph FROM users LIMIT 5;
--
-- 演示账号：任意种子用户手机号（如 13000000001）+ 密码 123456 可登录。
-- 新注册用户使用独立随机盐，算法一致。
-- 管理员和导游的角色权限请在 auth_init.sql、guides.sql 后继续执行：
-- sql/migrations/auth_rbac_upgrade.sql
-- ============================================================
