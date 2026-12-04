CREATE TABLE IF NOT EXISTS ai_monitor_plan_receipt (
    plan_id varchar(32) NOT NULL,
    version int NOT NULL,
    device_mac varchar(32) NOT NULL,
    received_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    PRIMARY KEY (plan_id,version,device_mac),
    FOREIGN KEY (plan_id) REFERENCES ai_monitor_plan(id) ON DELETE CASCADE
) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS ai_monitor_owner_practice (
    plan_id varchar(32) NOT NULL, version int NOT NULL, device_mac varchar(32) NOT NULL,
    session_key varchar(80) NOT NULL, last_event varchar(64) NOT NULL,
    state varchar(16) NOT NULL, step_index int NOT NULL,
    updated_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    PRIMARY KEY(plan_id,version,device_mac),
    FOREIGN KEY(plan_id) REFERENCES ai_monitor_plan(id) ON DELETE CASCADE
) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
