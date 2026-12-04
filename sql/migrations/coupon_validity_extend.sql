-- ============================================================
-- C 端营销闭环：券 / 活动有效期滚动延长（幂等，可重复执行）
-- 演示数据种子按生成时间算 60~90 天有效期，时间一过领券中心就空了。
-- 每次部署把有效期统一滚动到 [NOW()-1天, NOW()+180天]，保证答辩随时可演示。
-- ============================================================

UPDATE coupon_templates
SET valid_from = DATE_SUB(NOW(), INTERVAL 1 DAY),
    valid_until = DATE_ADD(NOW(), INTERVAL 180 DAY)
WHERE status_code = 'active'
  AND valid_until < NOW();

UPDATE user_coupons
SET valid_from = DATE_SUB(NOW(), INTERVAL 1 DAY),
    valid_until = DATE_ADD(NOW(), INTERVAL 180 DAY)
WHERE status_code = 'available'
  AND valid_until < NOW();

UPDATE promotions
SET start_time = DATE_SUB(NOW(), INTERVAL 1 DAY),
    end_time = DATE_ADD(NOW(), INTERVAL 180 DAY)
WHERE status_code = 'active'
  AND end_time < NOW();
