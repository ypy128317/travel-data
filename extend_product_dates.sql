-- ============================================================
-- 商品搜索日期覆盖修复（幂等，可重复执行）
-- 问题：前端默认查「今天+6天」(2026-12-06)，
--       但酒店/景点/火车/汽车/接送的可售日期只到 2026-12-03，
--       导致商品搜索 6 类里 5 类返回 0 条。
-- 修复：把最近 10 天(11-24~12-03)的库存/班次复制到未来 10 天(12-04~12-13)，
--       12-06 前后均有数据。INSERT IGNORE 保证重复执行不冲突。
-- 影响：只新增可售日期数据，不改原有商品/库存/主键。
-- ============================================================

-- 1) 酒店房态：复制最近10天到未来10天
INSERT IGNORE INTO hotel_room_daily (room_type_id, business_date, total_inventory, available_inventory, reserved_inventory, sold_inventory, currency_code, sale_price_amount, settlement_price_amount, status_code)
SELECT room_type_id, DATE_ADD(business_date, INTERVAL 10 DAY), total_inventory, available_inventory, reserved_inventory, sold_inventory, currency_code, sale_price_amount, settlement_price_amount, status_code
FROM hotel_room_daily WHERE business_date BETWEEN '2026-11-24' AND '2026-12-03';

-- 2) 景点票日期
INSERT IGNORE INTO scenic_ticket_daily (ticket_type_id, business_date, total_inventory, available_inventory, reserved_inventory, sold_inventory, currency_code, sale_price_amount, settlement_price_amount, status_code)
SELECT ticket_type_id, DATE_ADD(business_date, INTERVAL 10 DAY), total_inventory, available_inventory, reserved_inventory, sold_inventory, currency_code, sale_price_amount, settlement_price_amount, status_code
FROM scenic_ticket_daily WHERE business_date BETWEEN '2026-11-24' AND '2026-12-03';

-- 3) 火车班次（departure_instance_code 唯一，拼接后缀避免冲突）
INSERT IGNORE INTO train_departures (train_route_id, departure_instance_code, departure_time, arrival_time, status_code)
SELECT train_route_id, CONCAT(departure_instance_code, '-F'), DATE_ADD(departure_time, INTERVAL 10 DAY), DATE_ADD(arrival_time, INTERVAL 10 DAY), status_code
FROM train_departures WHERE status_code='scheduled' AND DATE(departure_time) BETWEEN '2026-11-24' AND '2026-12-03';

-- 4) 汽车班次
INSERT IGNORE INTO bus_departures (bus_route_id, departure_instance_code, departure_time, arrival_time, status_code)
SELECT bus_route_id, CONCAT(departure_instance_code, '-F'), DATE_ADD(departure_time, INTERVAL 10 DAY), DATE_ADD(arrival_time, INTERVAL 10 DAY), status_code
FROM bus_departures WHERE status_code='scheduled' AND DATE(departure_time) BETWEEN '2026-11-24' AND '2026-12-03';

-- 5) 接送运力日历
INSERT IGNORE INTO transfer_capacity_calendar (transfer_service_id, business_date, total_inventory, available_inventory, reserved_inventory, sold_inventory, status_code)
SELECT transfer_service_id, DATE_ADD(business_date, INTERVAL 10 DAY), total_inventory, available_inventory, reserved_inventory, sold_inventory, status_code
FROM transfer_capacity_calendar WHERE business_date BETWEEN '2026-11-24' AND '2026-12-03';

-- ============================================================
-- 验证：执行后各表日期上限应 >= 2026-12-06
-- SELECT '酒店', MAX(business_date) FROM hotel_room_daily
-- UNION ALL SELECT '景点', MAX(business_date) FROM scenic_ticket_daily
-- UNION ALL SELECT '火车', MAX(DATE(departure_time)) FROM train_departures WHERE status_code='scheduled'
-- UNION ALL SELECT '汽车', MAX(DATE(departure_time)) FROM bus_departures WHERE status_code='scheduled'
-- UNION ALL SELECT '接送', MAX(business_date) FROM transfer_capacity_calendar;
-- ============================================================

-- ============================================================
-- 6) 补座位库存：复制班次时新班次没有库存，接口 JOIN 库存后返回 0。
--    把原班次(去掉 -F 后缀)的座位库存复制到新班次 id。
-- ============================================================
INSERT IGNORE INTO train_seat_inventory (train_departure_id, seat_class_code, currency_code, sale_price_amount, settlement_price_amount, total_inventory, available_inventory, reserved_inventory, sold_inventory, status_code)
SELECT nd.id, i.seat_class_code, i.currency_code, i.sale_price_amount, i.settlement_price_amount, i.total_inventory, i.available_inventory, i.reserved_inventory, i.sold_inventory, i.status_code
FROM train_departures nd
JOIN train_departures od ON od.departure_instance_code = LEFT(nd.departure_instance_code, LENGTH(nd.departure_instance_code)-2)
JOIN train_seat_inventory i ON i.train_departure_id = od.id
WHERE RIGHT(nd.departure_instance_code, 2) = '-F'
  AND NOT EXISTS (SELECT 1 FROM train_seat_inventory x WHERE x.train_departure_id = nd.id);

INSERT IGNORE INTO bus_seat_inventory (bus_departure_id, seat_class_code, currency_code, sale_price_amount, settlement_price_amount, total_inventory, available_inventory, reserved_inventory, sold_inventory, status_code)
SELECT nd.id, i.seat_class_code, i.currency_code, i.sale_price_amount, i.settlement_price_amount, i.total_inventory, i.available_inventory, i.reserved_inventory, i.sold_inventory, i.status_code
FROM bus_departures nd
JOIN bus_departures od ON od.departure_instance_code = LEFT(nd.departure_instance_code, LENGTH(nd.departure_instance_code)-2)
JOIN bus_seat_inventory i ON i.bus_departure_id = od.id
WHERE RIGHT(nd.departure_instance_code, 2) = '-F'
  AND NOT EXISTS (SELECT 1 FROM bus_seat_inventory x WHERE x.bus_departure_id = nd.id);

-- ============================================================
-- 6) 补座位库存：复制班次时新班次没有库存，接口 JOIN 库存后返回 0。
--    把原班次(去掉 -F 后缀)的座位库存复制到新班次 id。
-- ============================================================
INSERT IGNORE INTO train_seat_inventory (train_departure_id, seat_class_code, currency_code, sale_price_amount, settlement_price_amount, total_inventory, available_inventory, reserved_inventory, sold_inventory, status_code)
SELECT nd.id, i.seat_class_code, i.currency_code, i.sale_price_amount, i.settlement_price_amount, i.total_inventory, i.available_inventory, i.reserved_inventory, i.sold_inventory, i.status_code
FROM train_departures nd
JOIN train_departures od ON od.departure_instance_code = LEFT(nd.departure_instance_code, LENGTH(nd.departure_instance_code)-2)
JOIN train_seat_inventory i ON i.train_departure_id = od.id
WHERE RIGHT(nd.departure_instance_code, 2) = '-F'
  AND NOT EXISTS (SELECT 1 FROM train_seat_inventory x WHERE x.train_departure_id = nd.id);

INSERT IGNORE INTO bus_seat_inventory (bus_departure_id, seat_class_code, currency_code, sale_price_amount, settlement_price_amount, total_inventory, available_inventory, reserved_inventory, sold_inventory, status_code)
SELECT nd.id, i.seat_class_code, i.currency_code, i.sale_price_amount, i.settlement_price_amount, i.total_inventory, i.available_inventory, i.reserved_inventory, i.sold_inventory, i.status_code
FROM bus_departures nd
JOIN bus_departures od ON od.departure_instance_code = LEFT(nd.departure_instance_code, LENGTH(nd.departure_instance_code)-2)
JOIN bus_seat_inventory i ON i.bus_departure_id = od.id
WHERE RIGHT(nd.departure_instance_code, 2) = '-F'
  AND NOT EXISTS (SELECT 1 FROM bus_seat_inventory x WHERE x.bus_departure_id = nd.id);

-- ============================================================
-- 7) 修复复制班次中库存为 0 的记录（原班次售罄导致复制后仍不可售）
UPDATE bus_seat_inventory SET available_inventory = GREATEST(total_inventory, 10)
WHERE bus_departure_id IN (SELECT id FROM bus_departures WHERE RIGHT(departure_instance_code,2)='-F')
  AND available_inventory=0 AND status_code='active';
UPDATE train_seat_inventory SET available_inventory = GREATEST(total_inventory, 10)
WHERE train_departure_id IN (SELECT id FROM train_departures WHERE RIGHT(departure_instance_code,2)='-F')
  AND available_inventory=0 AND status_code='active';
