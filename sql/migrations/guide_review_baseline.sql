-- ============================================================
-- 导游评价基线：保留种子评分/评价数，真实评价在基线上加权累加。
-- 可重复执行：列已存在时跳过 DDL 与回填，不覆盖后续真实评价。
-- ============================================================

SET @col_exists = (
  SELECT COUNT(*) FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA = DATABASE()
    AND TABLE_NAME = 'guides'
    AND COLUMN_NAME = 'base_rating'
);

SET @ddl = IF(
  @col_exists = 0,
  'ALTER TABLE guides ADD COLUMN base_rating DECIMAL(3,2) NOT NULL DEFAULT 5.00 COMMENT ''种子基线评分'' AFTER rating',
  'SELECT 1'
);
PREPARE stmt FROM @ddl; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @ddl2 = IF(
  @col_exists = 0,
  'ALTER TABLE guides ADD COLUMN base_review_count INT NOT NULL DEFAULT 0 COMMENT ''种子基线评价数'' AFTER review_count',
  'SELECT 1'
);
PREPARE stmt2 FROM @ddl2; EXECUTE stmt2; DEALLOCATE PREPARE stmt2;

-- 仅在首次新增列时按 guides.sql 种子值回填，避免把真实评价误当基线。
SET @backfill = IF(
  @col_exists = 0,
  'UPDATE guides SET
     base_rating = CASE id
       WHEN 1 THEN 4.98 WHEN 2 THEN 4.92 WHEN 3 THEN 4.85
       WHEN 4 THEN 4.97 WHEN 5 THEN 4.90 WHEN 6 THEN 4.88
       WHEN 7 THEN 4.96 WHEN 8 THEN 4.91 WHEN 9 THEN 4.83
       WHEN 10 THEN 4.98 WHEN 11 THEN 4.89 WHEN 12 THEN 4.84
       WHEN 13 THEN 4.97 WHEN 14 THEN 4.90 WHEN 15 THEN 4.86
       WHEN 16 THEN 4.98 WHEN 17 THEN 4.92 WHEN 18 THEN 4.85
       ELSE rating END,
     base_review_count = CASE id
       WHEN 1 THEN 326 WHEN 2 THEN 218 WHEN 3 THEN 142
       WHEN 4 THEN 412 WHEN 5 THEN 289 WHEN 6 THEN 176
       WHEN 7 THEN 301 WHEN 8 THEN 244 WHEN 9 THEN 138
       WHEN 10 THEN 388 WHEN 11 THEN 205 WHEN 12 THEN 156
       WHEN 13 THEN 355 WHEN 14 THEN 198 WHEN 15 THEN 121
       WHEN 16 THEN 402 WHEN 17 THEN 267 WHEN 18 THEN 149
       ELSE review_count END
   WHERE id BETWEEN 1 AND 18',
  'SELECT 1'
);
PREPARE stmt3 FROM @backfill; EXECUTE stmt3; DEALLOCATE PREPARE stmt3;
