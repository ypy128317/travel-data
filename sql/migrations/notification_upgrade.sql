-- 通知中心：统一承接派单、退款审批、客服消息三类站内通知。
-- 可重复执行。recipient_type: user / guide / admin
-- recipient_id: user->users.id; guide->guides.id; admin->0（全体管理员共享）
CREATE TABLE IF NOT EXISTS notifications (
    id BIGINT NOT NULL AUTO_INCREMENT,
    recipient_type VARCHAR(20) NOT NULL COMMENT 'user=游客 guide=导游 admin=管理员',
    recipient_id BIGINT NOT NULL DEFAULT 0 COMMENT '接收方ID，admin 固定 0',
    type_code VARCHAR(40) NOT NULL COMMENT 'dispatch/refund_request/chat_message/refund_result/dispatch_result',
    title VARCHAR(200) NOT NULL,
    body VARCHAR(1000) NOT NULL DEFAULT '',
    target_url VARCHAR(300) NOT NULL DEFAULT '' COMMENT '前端跳转目标，如 #refund / guide:work / admin:refunds',
    ref_id BIGINT NOT NULL DEFAULT 0 COMMENT '关联业务ID（派单ID/退款申请ID/会话ID）',
    is_read TINYINT NOT NULL DEFAULT 0,
    created_at DATETIME NOT NULL,
    read_at DATETIME NULL,
    PRIMARY KEY (id),
    KEY idx_noti_recipient (recipient_type, recipient_id, is_read, id),
    KEY idx_noti_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='站内通知中心';
