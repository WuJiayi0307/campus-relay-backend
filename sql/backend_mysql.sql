CREATE TABLE IF NOT EXISTS BackendTaskTimeSlot (
    task_id BIGINT NOT NULL, `date` DATE NOT NULL, slot_id INT NOT NULL,
    PRIMARY KEY (task_id, `date`, slot_id), CHECK (slot_id BETWEEN 1 AND 48),
    FOREIGN KEY (task_id) REFERENCES `Task`(task_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS BackendSession (
    token_digest CHAR(64) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    role VARCHAR(16) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    subject VARCHAR(20) COLLATE utf8mb4_bin NOT NULL,
    expires_at DATETIME(6) NOT NULL,
    INDEX (expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS BackendIdempotency (
    role VARCHAR(16) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    subject VARCHAR(20) COLLATE utf8mb4_bin NOT NULL,
    request_key VARCHAR(128) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    fingerprint CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    result JSON NOT NULL,
    PRIMARY KEY (role, subject, request_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS BackendImageBlob (
    image_id BIGINT PRIMARY KEY, content MEDIUMBLOB NOT NULL,
    FOREIGN KEY (image_id) REFERENCES `Image`(image_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS BackendStudentContact (
    student_id VARCHAR(20) PRIMARY KEY, contact VARCHAR(128) NOT NULL,
    FOREIGN KEY (student_id) REFERENCES `Student`(student_id),
    CHECK (CHAR_LENGTH(TRIM(contact)) > 0)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS BackendContactRequest (
    acceptance_id BIGINT NOT NULL, requester_id VARCHAR(20) NOT NULL,
    status VARCHAR(8) NOT NULL, requested_at DATETIME(6) NOT NULL, responded_at DATETIME(6),
    PRIMARY KEY (acceptance_id, requester_id),
    FOREIGN KEY (acceptance_id) REFERENCES `TaskAcceptance`(acceptance_id),
    FOREIGN KEY (requester_id) REFERENCES `Student`(student_id),
    CHECK (status IN ('PENDING', 'APPROVED', 'REJECTED')),
    CHECK ((status = 'PENDING') = (responded_at IS NULL))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS BackendWriteLock (
    id TINYINT PRIMARY KEY CHECK (id=1)
) ENGINE=InnoDB;

INSERT IGNORE INTO BackendWriteLock (id) VALUES (1);
