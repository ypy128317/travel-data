-- ============================================================
-- 真人导游订单内聊天
-- 适用：已执行 guide_dispatch_upgrade.sql 的数据库
-- 仅新增聊天表，不修改已有订单或导游数据
-- ============================================================

CREATE TABLE IF NOT EXISTS guide_conversations (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    booking_id BIGINT UNSIGNED NOT NULL,
    customer_id BIGINT UNSIGNED NOT NULL,
    guide_id BIGINT UNSIGNED NOT NULL,
    status_code VARCHAR(20) NOT NULL DEFAULT 'active'
        COMMENT 'active=沟通中，closed=已结束',
    last_message_at DATETIME NULL,
    customer_last_read_at DATETIME NULL,
    guide_last_read_at DATETIME NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    UNIQUE KEY uk_guide_conversations_booking (booking_id),
    KEY idx_guide_conversations_customer (customer_id, status_code),
    KEY idx_guide_conversations_guide (guide_id, status_code),
    KEY idx_guide_conversations_last_message (last_message_at),
    CONSTRAINT fk_guide_conversations_booking
        FOREIGN KEY (booking_id) REFERENCES guide_bookings (id),
    CONSTRAINT fk_guide_conversations_customer
        FOREIGN KEY (customer_id) REFERENCES users (id),
    CONSTRAINT fk_guide_conversations_guide
        FOREIGN KEY (guide_id) REFERENCES guides (id)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '导游预约订单会话';

CREATE TABLE IF NOT EXISTS guide_messages (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    conversation_id BIGINT UNSIGNED NOT NULL,
    booking_id BIGINT UNSIGNED NOT NULL,
    sender_role VARCHAR(20) NOT NULL COMMENT 'customer/guide/system',
    sender_id BIGINT UNSIGNED NULL,
    message_type VARCHAR(20) NOT NULL DEFAULT 'text' COMMENT 'text/system',
    content VARCHAR(2000) NOT NULL,
    created_at DATETIME NOT NULL,
    KEY idx_guide_messages_conversation (conversation_id, id),
    KEY idx_guide_messages_booking (booking_id, id),
    CONSTRAINT fk_guide_messages_conversation
        FOREIGN KEY (conversation_id) REFERENCES guide_conversations (id),
    CONSTRAINT fk_guide_messages_booking
        FOREIGN KEY (booking_id) REFERENCES guide_bookings (id)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '导游订单聊天消息';
