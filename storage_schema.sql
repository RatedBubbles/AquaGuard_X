CREATE TABLE agx_diagnosis_records (
    id CHAR(36) NOT NULL,
    created_at DATETIME(6) NOT NULL COMMENT 'UTC',
    source_head DOUBLE NOT NULL,
    deltas JSON NOT NULL,
    fusion_top3 JSON NOT NULL,
    agreement_level VARCHAR(16) NULL,
    request_hash CHAR(64) NOT NULL,
    model_version VARCHAR(128) NULL,
    PRIMARY KEY (id),
    KEY idx_agx_diagnosis_created_at (created_at),
    KEY idx_agx_diagnosis_request_hash (request_hash)
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_unicode_ci;

CREATE TABLE agx_disposal_records (
    id CHAR(36) NOT NULL,
    created_at DATETIME(6) NOT NULL COMMENT 'UTC',
    source ENUM('api_dispatch', 'agent_dispatch') NOT NULL,
    source_head DOUBLE NOT NULL,
    deltas JSON NOT NULL,
    fusion_top3 JSON NOT NULL,
    agreement_level VARCHAR(16) NULL,
    start VARCHAR(64) NOT NULL,
    engine VARCHAR(128) NULL,
    model VARCHAR(255) NULL,
    report MEDIUMTEXT NULL,
    tool_trace JSON NOT NULL,
    fallback_reason TEXT NULL,
    request_hash CHAR(64) NOT NULL,
    model_version VARCHAR(128) NULL,
    PRIMARY KEY (id),
    KEY idx_agx_disposal_created_at (created_at),
    KEY idx_agx_disposal_source_created_at (source, created_at),
    KEY idx_agx_disposal_request_hash (request_hash)
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_unicode_ci;