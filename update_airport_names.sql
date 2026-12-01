-- 将 flight/transport_hubs 里的模拟机场名替换为真实机场名
-- 按 city_area_id 匹配，只改 airport 类型；成都两个 hub 分别配天府/双流
-- 执行：docker exec -i travel-mysql mysql -uroot -p<pwd> travel < update_airport_names.sql

UPDATE travel.transport_hubs SET hub_name='北京首都国际机场'   WHERE hub_type_code='airport' AND city_area_id=2;
UPDATE travel.transport_hubs SET hub_name='天津滨海国际机场'   WHERE hub_type_code='airport' AND city_area_id=20;
UPDATE travel.transport_hubs SET hub_name='石家庄正定国际机场' WHERE hub_type_code='airport' AND city_area_id=38;
UPDATE travel.transport_hubs SET hub_name='上海虹桥国际机场'   WHERE hub_type_code='airport' AND city_area_id=786;
UPDATE travel.transport_hubs SET hub_name='南京禄口国际机场'   WHERE hub_type_code='airport' AND city_area_id=804;
UPDATE travel.transport_hubs SET hub_name='杭州萧山国际机场'   WHERE hub_type_code='airport' AND city_area_id=915;
UPDATE travel.transport_hubs SET hub_name='宁波栎社国际机场'   WHERE hub_type_code='airport' AND city_area_id=929;
UPDATE travel.transport_hubs SET hub_name='厦门高崎国际机场'   WHERE hub_type_code='airport' AND city_area_id=1154;
UPDATE travel.transport_hubs SET hub_name='青岛胶东国际机场'   WHERE hub_type_code='airport' AND city_area_id=1348;
UPDATE travel.transport_hubs SET hub_name='郑州新郑国际机场'   WHERE hub_type_code='airport' AND city_area_id=1491;
UPDATE travel.transport_hubs SET hub_name='武汉天河国际机场'   WHERE hub_type_code='airport' AND city_area_id=1668;
UPDATE travel.transport_hubs SET hub_name='广州白云国际机场'   WHERE hub_type_code='airport' AND city_area_id=1922;
UPDATE travel.transport_hubs SET hub_name='深圳宝安国际机场'   WHERE hub_type_code='airport' AND city_area_id=1945;
UPDATE travel.transport_hubs SET hub_name='南宁吴圩国际机场'   WHERE hub_type_code='airport' AND city_area_id=2068;
UPDATE travel.transport_hubs SET hub_name='海口美兰国际机场'   WHERE hub_type_code='airport' AND city_area_id=2192;
UPDATE travel.transport_hubs SET hub_name='重庆江北国际机场'   WHERE hub_type_code='airport' AND city_area_id=2238;
UPDATE travel.transport_hubs SET hub_name='贵阳龙洞堡国际机场' WHERE hub_type_code='airport' AND city_area_id=2476;
UPDATE travel.transport_hubs SET hub_name='昆明长水国际机场'   WHERE hub_type_code='airport' AND city_area_id=2574;
UPDATE travel.transport_hubs SET hub_name='拉萨贡嘎国际机场'   WHERE hub_type_code='airport' AND city_area_id=2720;
UPDATE travel.transport_hubs SET hub_name='西安咸阳国际机场'   WHERE hub_type_code='airport' AND city_area_id=2802;
-- 成都两个机场 hub：116=天府，117=双流（按 id 精确更新，覆盖上面的通用 UPDATE）
UPDATE travel.transport_hubs SET hub_name='成都天府国际机场' WHERE id=116;
UPDATE travel.transport_hubs SET hub_name='成都双流国际机场' WHERE id=117;
