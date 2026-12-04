CREATE TABLE mall_book_version (
  id varchar(32) PRIMARY KEY,
  title varchar(100) NOT NULL, author varchar(100) NOT NULL,
  paragraphs_json json NOT NULL,
  created_by bigint NULL, created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)
) ENGINE=InnoDB;

ALTER TABLE mall_order_item
  ADD COLUMN book_version_id varchar(32) NULL,
  ADD COLUMN reading_child_id varchar(32) NULL,
  ADD INDEX mall_child_book_order(reading_child_id,book_version_id,order_id);

UPDATE sys_params SET param_value=JSON_REMOVE(param_value,'$.features.knowledgeBase')
WHERE param_code='system-web.menu' AND JSON_VALID(param_value)
  AND JSON_CONTAINS_PATH(param_value,'one','$.features.knowledgeBase');
UPDATE sys_params SET param_value=JSON_REMOVE(param_value,
  JSON_UNQUOTE(JSON_SEARCH(param_value,'one','knowledgeBase',NULL,'$.groups.featureManagement[*]')))
WHERE param_code='system-web.menu' AND JSON_VALID(param_value)
  AND JSON_SEARCH(param_value,'one','knowledgeBase',NULL,'$.groups.featureManagement[*]') IS NOT NULL;
