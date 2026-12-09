CREATE TABLE IF NOT EXISTS BackendCreditAdjustment (
    credit_ledger_id BIGINT PRIMARY KEY,
    admin_id BIGINT NOT NULL,
    reason VARCHAR(500) NOT NULL,
    appeal_id BIGINT NULL,
    original_ledger_id BIGINT NULL UNIQUE,
    FOREIGN KEY (credit_ledger_id) REFERENCES CreditLedger(credit_ledger_id),
    FOREIGN KEY (admin_id) REFERENCES Administrator(admin_id),
    FOREIGN KEY (appeal_id) REFERENCES Appeal(appeal_id),
    FOREIGN KEY (original_ledger_id) REFERENCES CreditLedger(credit_ledger_id),
    CHECK ((appeal_id IS NULL) = (original_ledger_id IS NULL))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS BackendNotification (
    notification_id BIGINT PRIMARY KEY,
    student_id VARCHAR(20) NOT NULL,
    kind VARCHAR(32) NOT NULL,
    title VARCHAR(100) NOT NULL,
    body VARCHAR(500) NOT NULL,
    task_id BIGINT NULL,
    appeal_id BIGINT NULL,
    score_change INT NULL,
    created_at DATETIME(6) NOT NULL,
    read_at DATETIME(6) NULL,
    reminder_key VARCHAR(96) NULL,
    FOREIGN KEY (student_id) REFERENCES Student(student_id),
    FOREIGN KEY (task_id) REFERENCES Task(task_id),
    FOREIGN KEY (appeal_id) REFERENCES Appeal(appeal_id),
    INDEX (student_id, notification_id),
    UNIQUE (student_id, reminder_key)
) ENGINE=InnoDB;
