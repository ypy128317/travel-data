-- 给武汉(areaId=1668, hub=83 武汉天河)补热门航线，让从武汉出发也能演示航班匹配
-- 每条航线 3 个可售航班（12-06/07/08），各带经济舱+商务舱库存
-- 可直接在 Navicat 中对 travel 库执行

-- 1) 航线：武汉→成都(2278, hub 116 天府)  CZ3128  120分钟
INSERT INTO travel.flight_routes (route_code, flight_no, airline_code, supplier_id, departure_hub_id, arrival_hub_id, departure_area_id, arrival_area_id, duration_minutes, status_code)
VALUES ('FLTWH0001','CZ3128','CZ',60,83,116,1668,2278,120,'active');
SET @r1 = LAST_INSERT_ID();
-- 2) 航线：武汉→北京(2, hub 2 首都)  CA1324  115分钟
INSERT INTO travel.flight_routes (route_code, flight_no, airline_code, supplier_id, departure_hub_id, arrival_hub_id, departure_area_id, arrival_area_id, duration_minutes, status_code)
VALUES ('FLTWH0002','CA1324','CA',60,83,2,1668,2,115,'active');
SET @r2 = LAST_INSERT_ID();
-- 3) 航线：武汉→上海(786, hub 38 虹桥)  MU2510  100分钟
INSERT INTO travel.flight_routes (route_code, flight_no, airline_code, supplier_id, departure_hub_id, arrival_hub_id, departure_area_id, arrival_area_id, duration_minutes, status_code)
VALUES ('FLTWH0003','MU2510','MU',60,83,38,1668,786,100,'active');
SET @r3 = LAST_INSERT_ID();
-- 4) 航线：武汉→广州(1922, hub 89 白云)  CZ3780  105分钟
INSERT INTO travel.flight_routes (route_code, flight_no, airline_code, supplier_id, departure_hub_id, arrival_hub_id, departure_area_id, arrival_area_id, duration_minutes, status_code)
VALUES ('FLTWH0004','CZ3780','CZ',60,83,89,1668,1922,105,'active');
SET @r4 = LAST_INSERT_ID();

-- 航班实例：每条航线 3 天（12-06/07/08），状态 scheduled
INSERT INTO travel.flight_departures (flight_route_id, departure_instance_code, departure_time, arrival_time, rule_payload, status_code)
SELECT @r1, '20261206-WH1', '2026-12-06 08:30:00', '2026-12-06 10:30:00', JSON_OBJECT('meal', TRUE), 'scheduled'
UNION ALL SELECT @r1, '20261207-WH1', '2026-12-07 08:30:00', '2026-12-07 10:30:00', JSON_OBJECT('meal', TRUE), 'scheduled'
UNION ALL SELECT @r1, '20261208-WH1', '2026-12-08 08:30:00', '2026-12-08 10:30:00', JSON_OBJECT('meal', TRUE), 'scheduled'
UNION ALL SELECT @r2, '20261206-WH2', '2026-12-06 09:15:00', '2026-12-06 11:10:00', JSON_OBJECT('meal', TRUE), 'scheduled'
UNION ALL SELECT @r2, '20261207-WH2', '2026-12-07 09:15:00', '2026-12-07 11:10:00', JSON_OBJECT('meal', TRUE), 'scheduled'
UNION ALL SELECT @r2, '20261208-WH2', '2026-12-08 09:15:00', '2026-12-08 11:10:00', JSON_OBJECT('meal', TRUE), 'scheduled'
UNION ALL SELECT @r3, '20261206-WH3', '2026-12-06 10:00:00', '2026-12-06 11:40:00', JSON_OBJECT('meal', TRUE), 'scheduled'
UNION ALL SELECT @r3, '20261207-WH3', '2026-12-07 10:00:00', '2026-12-07 11:40:00', JSON_OBJECT('meal', TRUE), 'scheduled'
UNION ALL SELECT @r3, '20261208-WH3', '2026-12-08 10:00:00', '2026-12-08 11:40:00', JSON_OBJECT('meal', TRUE), 'scheduled'
UNION ALL SELECT @r4, '20261206-WH4', '2026-12-06 11:20:00', '2026-12-06 13:05:00', JSON_OBJECT('meal', TRUE), 'scheduled'
UNION ALL SELECT @r4, '20261207-WH4', '2026-12-07 11:20:00', '2026-12-07 13:05:00', JSON_OBJECT('meal', TRUE), 'scheduled'
UNION ALL SELECT @r4, '20261208-WH4', '2026-12-08 11:20:00', '2026-12-08 13:05:00', JSON_OBJECT('meal', TRUE), 'scheduled';

-- 舱位库存：每个新航班配经济舱 + 商务舱
INSERT INTO travel.flight_cabin_inventory (flight_departure_id, cabin_class_code, currency_code, sale_price_amount, settlement_price_amount, total_inventory, available_inventory, reserved_inventory, sold_inventory, status_code)
SELECT d.id, 'economy', 'CNY', 680.00, 530.00, 120, 100, 0, 20, 'active'
FROM travel.flight_departures d WHERE d.departure_instance_code LIKE '202612%-WH%'
UNION ALL
SELECT d.id, 'business', 'CNY', 1580.00, 1230.00, 20, 16, 0, 4, 'active'
FROM travel.flight_departures d WHERE d.departure_instance_code LIKE '202612%-WH%';

SELECT '武汉航线补充完成' AS result;
