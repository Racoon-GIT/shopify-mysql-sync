-- online_accessories: accessories sold on racoon-lab.it (socks, beanies, charms, laces, keyrings).
-- Writer: shopify-mysql-sync (nightly, 03:00 Rome). Reader: Feed-Exporter (feeds accessori_google, accessori_meta).
-- Approved by Ale 2026-12-25 (GATE:1 + GATE:ddl). Plan: Feed-Exporter/docs/accessori-feed-plan.md
CREATE TABLE online_accessories (
    Variant_id        BIGINT        NOT NULL PRIMARY KEY,
    Family            VARCHAR(20)   NOT NULL,
    Variant_Title     TEXT,
    SKU               VARCHAR(255),
    Barcode           VARCHAR(255),
    Product_id        BIGINT        NOT NULL,
    Product_title     TEXT,
    Product_handle    VARCHAR(255),
    Vendor            VARCHAR(255),
    Product_Type      VARCHAR(255)  DEFAULT NULL,
    Price             DECIMAL(10,2),
    Compare_AT_Price  DECIMAL(10,2),
    Stock_Magazzino   INT           DEFAULT NULL,
    Inventory_Policy  VARCHAR(10)   DEFAULT NULL,
    Tags              TEXT,
    Collections       TEXT,
    Body_HTML         LONGTEXT      DEFAULT NULL,
    Product_Images    JSON          DEFAULT NULL,
    Synced_At         TIMESTAMP     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    KEY idx_product (Product_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
