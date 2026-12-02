-- ============================================================
-- 真人导游接单平台升级 v1
-- 适用：已经执行过 sql/guides.sql 的数据库
-- 特点：只新增字段和表，不删除已有导游、预约或订单数据
-- ============================================================

DELIMITER $$

DROP PROCEDURE IF EXISTS add_guide_booking_column$$
CREATE PROCEDURE add_guide_booking_column(
    IN p_column_name VARCHAR(64),
    IN p_column_ddl VARCHAR(500)
)
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME = 'guide_bookings'
          AND COLUMN_NAME = p_column_name
    ) THEN
        SET @guide_booking_ddl = CONCAT(
            'ALTER TABLE guide_bookings ADD COLUMN ',
            p_column_name,
            ' ',
            p_column_ddl
        );
        PREPARE guide_booking_stmt FROM @guide_booking_ddl;
        EXECUTE guide_booking_stmt;
        DEALLOCATE PREPARE guide_booking_stmt;
    END IF;
END$$

DROP PROCEDURE IF EXISTS add_guide_booking_index$$
CREATE PROCEDURE add_guide_booking_index(
    IN p_index_name VARCHAR(64),
    IN p_index_ddl VARCHAR(500)
)
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM information_schema.STATISTICS
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME = 'guide_bookings'
          AND INDEX_NAME = p_index_name
    ) THEN
        SET @guide_booking_index_ddl = CONCAT(
            'ALTER TABLE guide_bookings ADD ',
            p_index_ddl
        );
        PREPARE guide_booking_index_stmt FROM @guide_booking_index_ddl;
        EXECUTE guide_booking_index_stmt;
        DEALLOCATE PREPARE guide_booking_index_stmt;
    END IF;
END$$

DELIMITER ;

CALL add_guide_booking_column(
    'order_id',
    'BIGINT UNSIGNED NULL COMMENT ''关联 orders.id，导游服务统一走支付系统'''
);
CALL add_guide_booking_column(
    'allocation_mode',
    'VARCHAR(20) NOT NULL DEFAULT ''direct'' COMMENT ''direct=指定导游，platform=平台匹配'''
);
CALL add_guide_booking_column(
    'accept_deadline',
    'DATETIME NULL COMMENT ''当前批次导游最晚接单时间'''
);
CALL add_guide_booking_column(
    'accepted_at',
    'DATETIME NULL COMMENT ''导游接单时间'''
);
CALL add_guide_booking_column(
    'service_started_at',
    'DATETIME NULL COMMENT ''开始服务时间'''
);
CALL add_guide_booking_column(
    'service_finished_at',
    'DATETIME NULL COMMENT ''服务完成时间'''
);
CALL add_guide_booking_column(
    'platform_fee',
    'DECIMAL(12,2) NOT NULL DEFAULT 0.00 COMMENT ''平台服务佣金'''
);
CALL add_guide_booking_column(
    'guide_income',
    'DECIMAL(12,2) NOT NULL DEFAULT 0.00 COMMENT ''导游预计/实际收入'''
);
CALL add_guide_booking_column(
    'settlement_status',
    'VARCHAR(20) NOT NULL DEFAULT ''unsettled'' COMMENT ''unsettled/pending/settled/refund_pending/refunded'''
);
CALL add_guide_booking_column(
    'dispatch_round',
    'INT NOT NULL DEFAULT 0 COMMENT ''已派单轮次'''
);
CALL add_guide_booking_index(
    'uk_guide_bookings_order',
    'UNIQUE KEY uk_guide_bookings_order (order_id)'
);
CALL add_guide_booking_index(
    'idx_guide_bookings_dispatch',
    'KEY idx_guide_bookings_dispatch (status_code, accept_deadline)'
);

DROP PROCEDURE IF EXISTS add_guide_booking_column;
DROP PROCEDURE IF EXISTS add_guide_booking_index;

-- 平台匹配订单在导游接单前没有唯一导游，因此 guide_id 必须允许为空。
ALTER TABLE guide_bookings
    MODIFY COLUMN guide_id BIGINT UNSIGNED NULL COMMENT '最终接单导游；平台匹配阶段可为空';

CREATE TABLE IF NOT EXISTS guide_dispatch_tasks (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    booking_id BIGINT UNSIGNED NOT NULL COMMENT 'guide_bookings.id',
    guide_id BIGINT UNSIGNED NOT NULL COMMENT 'guide id',
    dispatch_round INT NOT NULL DEFAULT 1 COMMENT '派单轮次',
    status_code VARCHAR(20) NOT NULL DEFAULT 'pending'
        COMMENT 'pending=待响应，accepted=已接单，declined=已拒绝，expired=已超时，cancelled=已撤销',
    match_score DECIMAL(8,2) NOT NULL DEFAULT 0.00,
    offered_at DATETIME NOT NULL,
    expires_at DATETIME NOT NULL,
    responded_at DATETIME NULL,
    decline_reason VARCHAR(255) NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    UNIQUE KEY uk_guide_dispatch_booking_guide_round (booking_id, guide_id, dispatch_round),
    KEY idx_guide_dispatch_guide_status (guide_id, status_code, expires_at),
    KEY idx_guide_dispatch_booking_status (booking_id, status_code),
    CONSTRAINT fk_guide_dispatch_booking
        FOREIGN KEY (booking_id) REFERENCES guide_bookings (id),
    CONSTRAINT fk_guide_dispatch_guide
        FOREIGN KEY (guide_id) REFERENCES guides (id)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '导游派单任务';

CREATE TABLE IF NOT EXISTS guide_availability_locks (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    guide_id BIGINT UNSIGNED NOT NULL,
    service_date DATE NOT NULL,
    booking_id BIGINT UNSIGNED NOT NULL,
    status_code VARCHAR(20) NOT NULL DEFAULT 'active',
    expires_at DATETIME NULL COMMENT '待支付/待接单锁过期时间',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    UNIQUE KEY uk_guide_availability_guide_date (guide_id, service_date),
    KEY idx_guide_availability_booking (booking_id),
    CONSTRAINT fk_guide_availability_guide
        FOREIGN KEY (guide_id) REFERENCES guides (id),
    CONSTRAINT fk_guide_availability_booking
        FOREIGN KEY (booking_id) REFERENCES guide_bookings (id)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '导游档期占用锁';

CREATE TABLE IF NOT EXISTS guide_settlements (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    booking_id BIGINT UNSIGNED NOT NULL,
    guide_id BIGINT UNSIGNED NOT NULL,
    gross_amount DECIMAL(12,2) NOT NULL,
    platform_fee DECIMAL(12,2) NOT NULL,
    guide_income DECIMAL(12,2) NOT NULL,
    status_code VARCHAR(20) NOT NULL DEFAULT 'pending'
        COMMENT 'pending=待结算，settled=已结算，frozen=冻结，cancelled=已取消',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    settled_at DATETIME NULL,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    UNIQUE KEY uk_guide_settlements_booking (booking_id),
    KEY idx_guide_settlements_guide_status (guide_id, status_code),
    CONSTRAINT fk_guide_settlements_booking
        FOREIGN KEY (booking_id) REFERENCES guide_bookings (id),
    CONSTRAINT fk_guide_settlements_guide
        FOREIGN KEY (guide_id) REFERENCES guides (id)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '导游服务结算';

CREATE TABLE IF NOT EXISTS guide_booking_events (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    booking_id BIGINT UNSIGNED NOT NULL,
    event_type VARCHAR(50) NOT NULL,
    guide_id BIGINT UNSIGNED NULL,
    operator_role VARCHAR(20) NOT NULL,
    note VARCHAR(1000) NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    KEY idx_guide_booking_events_booking (booking_id, created_at),
    CONSTRAINT fk_guide_booking_events_booking
        FOREIGN KEY (booking_id) REFERENCES guide_bookings (id),
    CONSTRAINT fk_guide_booking_events_guide
        FOREIGN KEY (guide_id) REFERENCES guides (id)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '导游预约操作审计日志';

-- 兼容升级前已存在的预约，让历史订单继续出现在导游工作台。
UPDATE guide_bookings
SET platform_fee = ROUND(total_amount * 0.15, 2),
    guide_income = total_amount - ROUND(total_amount * 0.15, 2)
WHERE platform_fee = 0.00
  AND guide_income = 0.00
  AND status_code <> 'cancelled';

INSERT INTO guide_dispatch_tasks (
    booking_id, guide_id, dispatch_round, status_code, match_score,
    offered_at, expires_at, responded_at, decline_reason, created_at, updated_at
)
SELECT
    b.id,
    b.guide_id,
    1,
    CASE WHEN b.status_code = 'pending' THEN 'pending' ELSE 'accepted' END,
    0.00,
    b.created_at,
    CASE
        WHEN b.status_code = 'pending' THEN DATE_ADD(NOW(), INTERVAL 2 HOUR)
        ELSE b.created_at
    END,
    CASE WHEN b.status_code = 'pending' THEN NULL ELSE COALESCE(b.accepted_at, b.confirmed_at, b.created_at) END,
    NULL,
    b.created_at,
    b.updated_at
FROM guide_bookings b
WHERE b.guide_id IS NOT NULL
  AND b.status_code IN ('pending', 'confirmed', 'in_service', 'completed')
ON DUPLICATE KEY UPDATE
    status_code = VALUES(status_code),
    updated_at = VALUES(updated_at);
