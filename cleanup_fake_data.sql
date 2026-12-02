-- ============================================================
-- 清理模拟（假）数据，只保留真实用户及其买票数据
-- 用法：Navicat 选中 travel 库，按【第1步】【第2步】确认无误后，再执行【第3步】
--
-- 保留规则：手机号在白名单里的用户 = 真实账号，其余全部视为假数据删除
-- 保留内容：真实用户 + 他们的订单/支付/退款/出行人/会员/预约，以及全部商品基础数据
-- 删除内容：假用户 + 假订单及其所有交易关联数据
-- ============================================================

-- 【第1步】确认真实用户白名单（先跑这段，看结果对不对）
-- 如果你还有其他自己用过的手机号，请把它们加进下面 IN(...) 列表里
SELECT id, phone, nickname, created_at
FROM users
WHERE phone IN ('13000000001', '18633252219', '13912345678')
ORDER BY id;

-- 【第2步】确认将删除的假数据规模（先跑这段，心里有数）
SELECT
  (SELECT COUNT(*) FROM users)                                        AS 用户总数,
  (SELECT COUNT(*) FROM users WHERE phone NOT IN ('13000000001','18633252219','13912345678')) AS 将删除假用户数,
  (SELECT COUNT(*) FROM orders)                                       AS 订单总数,
  (SELECT COUNT(*) FROM orders WHERE user_id NOT IN
     (SELECT id FROM users WHERE phone IN ('13000000001','18633252219','13912345678'))) AS 将删除假订单数;

-- ============================================================
-- 【第3步】执行清理（确认第1、2步没问题后再跑整段）
-- ============================================================

-- 强烈建议：执行前先在服务器备份一次：
--   docker exec travel-mysql sh -c 'mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" travel' > travel_backup_$(date +%F).sql

SET FOREIGN_KEY_CHECKS = 0;

-- 记录要保留的真实用户 ID 到临时表
DROP TEMPORARY TABLE IF EXISTS keep_users;
CREATE TEMPORARY TABLE keep_users AS
  SELECT id FROM users WHERE phone IN ('13000000001', '18633252219', '13912345678');

-- 1) 删假订单的退款/支付/优惠/积分/明细等从表（按 order_id 关联）
DELETE rc FROM refund_records rc
  JOIN orders o ON rc.order_id = o.id
 WHERE o.user_id NOT IN (SELECT id FROM keep_users);
DELETE rr FROM refund_requests rr
  JOIN orders o ON rr.order_id = o.id
 WHERE o.user_id NOT IN (SELECT id FROM keep_users);
DELETE opd FROM order_promotion_details opd
  JOIN orders o ON opd.order_id = o.id
 WHERE o.user_id NOT IN (SELECT id FROM keep_users);
DELETE opu FROM order_point_usages opu
  JOIN orders o ON opu.order_id = o.id
 WHERE o.user_id NOT IN (SELECT id FROM keep_users);
DELETE ocu FROM order_coupon_usages ocu
  JOIN orders o ON ocu.order_id = o.id
 WHERE o.user_id NOT IN (SELECT id FROM keep_users);
DELETE pay FROM payments pay
  JOIN orders o ON pay.order_id = o.id
 WHERE o.user_id NOT IN (SELECT id FROM keep_users);
DELETE oi FROM order_items oi
  JOIN orders o ON oi.order_id = o.id
 WHERE o.user_id NOT IN (SELECT id FROM keep_users);

-- 2) 删假订单主表
DELETE FROM orders WHERE user_id NOT IN (SELECT id FROM keep_users);

-- 3) 删假用户的其他关联数据
DELETE FROM guide_bookings   WHERE user_id NOT IN (SELECT id FROM keep_users);
DELETE FROM user_sessions    WHERE user_id NOT IN (SELECT id FROM keep_users);
DELETE FROM user_coupons     WHERE user_id NOT IN (SELECT id FROM keep_users);
DELETE FROM member_point_ledger WHERE user_id NOT IN (SELECT id FROM keep_users);
DELETE FROM member_accounts  WHERE user_id NOT IN (SELECT id FROM keep_users);
DELETE FROM travelers        WHERE user_id NOT IN (SELECT id FROM keep_users);
DELETE FROM user_profiles    WHERE user_id NOT IN (SELECT id FROM keep_users);

-- 4) 删假用户主表
DELETE FROM users WHERE id NOT IN (SELECT id FROM keep_users);

DROP TEMPORARY TABLE IF EXISTS keep_users;
SET FOREIGN_KEY_CHECKS = 1;

-- 【第4步】验证清理结果（再跑这段）
SELECT
  (SELECT COUNT(*) FROM users)  AS 剩余用户数,
  (SELECT COUNT(*) FROM orders) AS 剩余订单数,
  (SELECT COUNT(*) FROM payments) AS 剩余支付数,
  (SELECT COUNT(*) FROM guide_bookings) AS 剩余导游预约数;
