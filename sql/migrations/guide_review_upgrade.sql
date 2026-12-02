-- ============================================================
-- 服务评价功能升级：游客完成服务后评价导游，自动更新导游评分
-- 可重复执行：表/列/索引已存在则跳过
-- ============================================================

CREATE TABLE IF NOT EXISTS guide_reviews (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    booking_id BIGINT UNSIGNED NOT NULL COMMENT 'guide_bookings.id，一单一评价',
    guide_id BIGINT UNSIGNED NOT NULL COMMENT '被评价导游 guides.id',
    user_id BIGINT UNSIGNED NOT NULL COMMENT '评价用户 users.id',
    order_id BIGINT UNSIGNED NULL COMMENT '关联订单 orders.id',
    rating TINYINT NOT NULL COMMENT '星级 1-5',
    comment VARCHAR(1000) NOT NULL DEFAULT '' COMMENT '评价内容',
    tags VARCHAR(500) NULL COMMENT '评价标签 JSON 数组，如 ["讲解专业","准时"]',
    status_code VARCHAR(20) NOT NULL DEFAULT 'active' COMMENT 'active=有效, hidden=屏蔽',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    UNIQUE KEY uk_guide_reviews_booking (booking_id),
    KEY idx_guide_reviews_guide (guide_id, status_code),
    KEY idx_guide_reviews_user (user_id, id),
    CONSTRAINT fk_gr_booking FOREIGN KEY (booking_id) REFERENCES guide_bookings (id),
    CONSTRAINT fk_gr_guide FOREIGN KEY (guide_id) REFERENCES guides (id),
    CONSTRAINT fk_gr_user FOREIGN KEY (user_id) REFERENCES users (id)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '导游服务评价表';
