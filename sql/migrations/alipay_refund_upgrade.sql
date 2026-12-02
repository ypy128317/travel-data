-- ============================================================
-- 支付宝沙箱真实退款闭环：支付渠道路由 + 退款回执落库
-- 可重复执行，不删除任何业务数据
--   payments.payment_channel      区分真实沙箱支付与 mock 演示支付
--   refund_records.alipay_refund_no   支付宝退款请求号 out_request_no
--   refund_records.alipay_trade_no    支付宝交易号 trade_no
-- ============================================================

DELIMITER $$
DROP PROCEDURE IF EXISTS add_alipay_refund_column$$
CREATE PROCEDURE add_alipay_refund_column(
    IN p_table VARCHAR(64),
    IN p_column VARCHAR(64),
    IN p_column_ddl VARCHAR(500)
)
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME = p_table
          AND COLUMN_NAME = p_column
    ) THEN
        SET @alipay_refund_ddl = CONCAT(
            'ALTER TABLE ', p_table, ' ADD COLUMN ', p_column, ' ', p_column_ddl
        );
        PREPARE alipay_refund_stmt FROM @alipay_refund_ddl;
        EXECUTE alipay_refund_stmt;
        DEALLOCATE PREPARE alipay_refund_stmt;
    END IF;
END$$
DELIMITER ;

CALL add_alipay_refund_column(
    'payments', 'payment_channel',
    'VARCHAR(30) NULL COMMENT ''alipay_sandbox=真实沙箱支付；NULL/mock=演示支付'' AFTER payment_method_code'
);
CALL add_alipay_refund_column(
    'payments', 'trade_no',
    'VARCHAR(80) NULL COMMENT ''支付宝交易号 trade_no'' AFTER payment_channel'
);
CALL add_alipay_refund_column(
    'refund_records', 'alipay_refund_no',
    'VARCHAR(80) NULL COMMENT ''支付宝退款请求号 out_request_no'''
);
CALL add_alipay_refund_column(
    'refund_records', 'alipay_trade_no',
    'VARCHAR(80) NULL COMMENT ''支付宝交易号 trade_no'''
);

DROP PROCEDURE IF EXISTS add_alipay_refund_column;

-- 历史真实沙箱支付单无法从表内直接判定渠道，保持 NULL（按演示支付处理），
-- 避免对历史单误调真实退款接口。新支付的沙箱回调会写入 alipay_sandbox。
