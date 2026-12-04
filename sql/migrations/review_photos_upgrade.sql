-- 导游评价晒图：幂等新增 image_urls 列（JSON 数组，存压缩后的 data URL）
SET @col_exists = (
  SELECT COUNT(*) FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA = DATABASE()
    AND TABLE_NAME = 'guide_reviews'
    AND COLUMN_NAME = 'image_urls'
);
SET @ddl = IF(
  @col_exists = 0,
  'ALTER TABLE guide_reviews ADD COLUMN image_urls JSON NULL AFTER tags',
  'SELECT 1'
);
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;
