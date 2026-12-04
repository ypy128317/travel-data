-- ============================================================
-- 杭州行程多样性：补充可售景点商品
-- 背景：原商品库杭州只有「西湖风景名胜区」一个景点，导致 AI 生成
--       5 日行程时每天只能推荐西湖门票（5 天全是西湖）。
-- 方案：新增灵隐飞来峰、河坊街、龙井茶园 3 个真实景点 + 票种 + 库存日历。
-- 说明：可重复执行（INSERT ... WHERE NOT EXISTS），不删除任何数据。
-- ============================================================

-- 1) 新增景点（杭州 area_id=915，供应商 SUP0109 → id=109）
INSERT INTO scenic_spots
    (scenic_code, scenic_name, scenic_type_code, rating_code, area_id, address,
     latitude, longitude, summary, tag_payload, open_time, close_time, supplier_id, status_code)
SELECT * FROM (
    SELECT 'HANGZHOU_LINGYIN' AS scenic_code, '灵隐飞来峰景区' AS scenic_name,
           'religious' AS scenic_type_code, '5A' AS rating_code, 915 AS area_id,
           '浙江省杭州市西湖区灵隐路法云弄1号' AS address,
           30.241900 AS latitude, 120.098900 AS longitude,
           '杭州灵隐飞来峰与灵隐寺，山林寺院与石刻造像结合的人文景区。' AS summary,
           JSON_ARRAY('sightseeing','culture','family') AS tag_payload,
           '07:00:00' AS open_time, '18:00:00' AS close_time,
           109 AS supplier_id, 'active' AS status_code
) AS t
WHERE NOT EXISTS (SELECT 1 FROM scenic_spots WHERE scenic_code='HANGZHOU_LINGYIN');

INSERT INTO scenic_spots
    (scenic_code, scenic_name, scenic_type_code, rating_code, area_id, address,
     latitude, longitude, summary, tag_payload, open_time, close_time, supplier_id, status_code)
SELECT * FROM (
    SELECT 'HANGZHOU_HEFANGJIE' AS scenic_code, '河坊街历史文化街区' AS scenic_name,
           'ancient_town' AS scenic_type_code, '4A' AS rating_code, 915 AS area_id,
           '浙江省杭州市上城区河坊街' AS address,
           30.242700 AS latitude, 120.168700 AS longitude,
           '杭州老城代表性街区，南宋御街与traditional小吃、手信集中地，适合夜游。' AS summary,
           JSON_ARRAY('sightseeing','food','night','family') AS tag_payload,
           '00:00:00' AS open_time, '23:59:00' AS close_time,
           109 AS supplier_id, 'active' AS status_code
) AS t
WHERE NOT EXISTS (SELECT 1 FROM scenic_spots WHERE scenic_code='HANGZHOU_HEFANGJIE');

INSERT INTO scenic_spots
    (scenic_code, scenic_name, scenic_type_code, rating_code, area_id, address,
     latitude, longitude, summary, tag_payload, open_time, close_time, supplier_id, status_code)
SELECT * FROM (
    SELECT 'HANGZHOU_LONGJING' AS scenic_code, '龙井茶文化景区' AS scenic_name,
           'ecological' AS scenic_type_code, '4A' AS rating_code, 915 AS area_id,
           '浙江省杭州市西湖区龙井路龙井村' AS address,
           30.225800 AS latitude, 120.116900 AS longitude,
           '西湖狮峰龙井茶园与村落片区，可体验采茶、品茶与山坞慢游。' AS summary,
           JSON_ARRAY('sightseeing','tea','ecological','family') AS tag_payload,
           '08:00:00' AS open_time, '17:30:00' AS close_time,
           109 AS supplier_id, 'active' AS status_code
) AS t
WHERE NOT EXISTS (SELECT 1 FROM scenic_spots WHERE scenic_code='HANGZHOU_LONGJING');

-- 2) 每个景点建 1 个成人票票种（幂等：按 ticket_type_code 判重）
INSERT INTO scenic_ticket_types
    (scenic_spot_id, ticket_type_code, ticket_type_name, ticket_category_code,
     benefit_payload, status_code)
SELECT s.id, 'HANGZHOU_LINGYIN_ADULT', '成人票', 'adult',
       JSON_OBJECT('enter_times', 1, 'refund_rule', 'T-1 free'), 'active'
FROM scenic_spots s WHERE s.scenic_code='HANGZHOU_LINGYIN'
  AND NOT EXISTS (SELECT 1 FROM scenic_ticket_types WHERE ticket_type_code='HANGZHOU_LINGYIN_ADULT');

INSERT INTO scenic_ticket_types
    (scenic_spot_id, ticket_type_code, ticket_type_name, ticket_category_code,
     benefit_payload, status_code)
SELECT s.id, 'HANGZHOU_HEFANGJIE_ADULT', '成人票', 'adult',
       JSON_OBJECT('enter_times', 1, 'refund_rule', 'T-1 free'), 'active'
FROM scenic_spots s WHERE s.scenic_code='HANGZHOU_HEFANGJIE'
  AND NOT EXISTS (SELECT 1 FROM scenic_ticket_types WHERE ticket_type_code='HANGZHOU_HEFANGJIE_ADULT');

INSERT INTO scenic_ticket_types
    (scenic_spot_id, ticket_type_code, ticket_type_name, ticket_category_code,
     benefit_payload, status_code)
SELECT s.id, 'HANGZHOU_LONGJING_ADULT', '成人票', 'adult',
       JSON_OBJECT('enter_times', 1, 'refund_rule', 'T-1 free'), 'active'
FROM scenic_spots s WHERE s.scenic_code='HANGZHOU_LONGJING'
  AND NOT EXISTS (SELECT 1 FROM scenic_ticket_types WHERE ticket_type_code='HANGZHOU_LONGJING_ADULT');

-- 3) 生成未来 30 天库存日历（tickets: 灵隐 45/河坊街 0(免费开放预约)/龙井 35）
--    注意：河坊街本质是免费街区，这里作为「预约guided服务」低价票 9 元，避免 0 元破坏价格展示。
INSERT INTO scenic_ticket_daily
    (ticket_type_id, business_date, total_inventory, available_inventory,
     reserved_inventory, sold_inventory, currency_code, sale_price_amount,
     settlement_price_amount, status_code)
SELECT tt.id, d.dt, inv.cap, inv.cap, 0, 0, 'CNY', inv.price,
       ROUND(inv.price * 0.7, 2), 'active'
FROM scenic_ticket_types tt
JOIN (
    SELECT 'HANGZHOU_LINGYIN_ADULT' AS code, 200 AS cap, 45.00 AS price
    UNION ALL SELECT 'HANGZHOU_HEFANGJIE_ADULT', 500, 9.00
    UNION ALL SELECT 'HANGZHOU_LONGJING_ADULT', 150, 35.00
) inv ON inv.code=tt.ticket_type_code
JOIN (
    SELECT CURDATE() + INTERVAL seq DAY AS dt
    FROM (
        SELECT 0 AS seq UNION ALL SELECT 1 UNION ALL SELECT 2 UNION ALL SELECT 3 UNION ALL SELECT 4
        UNION ALL SELECT 5 UNION ALL SELECT 6 UNION ALL SELECT 7 UNION ALL SELECT 8 UNION ALL SELECT 9
        UNION ALL SELECT 10 UNION ALL SELECT 11 UNION ALL SELECT 12 UNION ALL SELECT 13 UNION ALL SELECT 14
        UNION ALL SELECT 15 UNION ALL SELECT 16 UNION ALL SELECT 17 UNION ALL SELECT 18 UNION ALL SELECT 19
        UNION ALL SELECT 20 UNION ALL SELECT 21 UNION ALL SELECT 22 UNION ALL SELECT 23 UNION ALL SELECT 24
        UNION ALL SELECT 25 UNION ALL SELECT 26 UNION ALL SELECT 27 UNION ALL SELECT 28 UNION ALL SELECT 29
    ) n
) d
WHERE NOT EXISTS (
    SELECT 1 FROM scenic_ticket_daily std
    WHERE std.ticket_type_id=tt.id AND std.business_date=d.dt
);

-- 4) 补充第 4 个景点「京杭大运河杭州段」，保证 5 日行程 5 天景点完全不重复
INSERT INTO scenic_spots
    (scenic_code, scenic_name, scenic_type_code, rating_code, area_id, address,
     latitude, longitude, summary, tag_payload, open_time, close_time, supplier_id, status_code)
SELECT * FROM (
    SELECT 'HANGZHOU_CANAL' AS scenic_code, '京杭大运河杭州段' AS scenic_name,
           'cultural_square' AS scenic_type_code, '4A' AS rating_code, 915 AS area_id,
           '浙江省杭州市拱墅区运河沿线' AS address,
           30.284800 AS latitude, 120.155200 AS longitude,
           '京杭大运河杭州城区段，拱宸桥与桥西历史街区，适合夜游与城市慢行。' AS summary,
           JSON_ARRAY('sightseeing','culture','night','family') AS tag_payload,
           '00:00:00' AS open_time, '23:00:00' AS close_time,
           109 AS supplier_id, 'active' AS status_code
) AS t
WHERE NOT EXISTS (SELECT 1 FROM scenic_spots WHERE scenic_code='HANGZHOU_CANAL');

INSERT INTO scenic_ticket_types
    (scenic_spot_id, ticket_type_code, ticket_type_name, ticket_category_code,
     benefit_payload, status_code)
SELECT s.id, 'HANGZHOU_CANAL_ADULT', '成人票', 'adult',
       JSON_OBJECT('enter_times', 1, 'refund_rule', 'T-1 free'), 'active'
FROM scenic_spots s WHERE s.scenic_code='HANGZHOU_CANAL'
  AND NOT EXISTS (SELECT 1 FROM scenic_ticket_types WHERE ticket_type_code='HANGZHOU_CANAL_ADULT');

INSERT INTO scenic_ticket_daily
    (ticket_type_id, business_date, total_inventory, available_inventory,
     reserved_inventory, sold_inventory, currency_code, sale_price_amount,
     settlement_price_amount, status_code)
SELECT tt.id, d.dt, 300, 300, 0, 0, 'CNY', 25.00, 17.50, 'active'
FROM scenic_ticket_types tt
JOIN (
    SELECT CURDATE() + INTERVAL seq DAY AS dt
    FROM (
        SELECT 0 AS seq UNION ALL SELECT 1 UNION ALL SELECT 2 UNION ALL SELECT 3 UNION ALL SELECT 4
        UNION ALL SELECT 5 UNION ALL SELECT 6 UNION ALL SELECT 7 UNION ALL SELECT 8 UNION ALL SELECT 9
        UNION ALL SELECT 10 UNION ALL SELECT 11 UNION ALL SELECT 12 UNION ALL SELECT 13 UNION ALL SELECT 14
        UNION ALL SELECT 15 UNION ALL SELECT 16 UNION ALL SELECT 17 UNION ALL SELECT 18 UNION ALL SELECT 19
        UNION ALL SELECT 20 UNION ALL SELECT 21 UNION ALL SELECT 22 UNION ALL SELECT 23 UNION ALL SELECT 24
        UNION ALL SELECT 25 UNION ALL SELECT 26 UNION ALL SELECT 27 UNION ALL SELECT 28 UNION ALL SELECT 29
    ) n
) d ON 1=1
WHERE tt.ticket_type_code='HANGZHOU_CANAL_ADULT'
  AND NOT EXISTS (
    SELECT 1 FROM scenic_ticket_daily std
    WHERE std.ticket_type_id=tt.id AND std.business_date=d.dt
  );
