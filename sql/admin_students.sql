CREATE TABLE IF NOT EXISTS BackendAdministratorStudent (
    admin_id BIGINT PRIMARY KEY,
    student_id VARCHAR(20) NOT NULL UNIQUE,
    CONSTRAINT backend_admin_student_admin_fk FOREIGN KEY (admin_id) REFERENCES Administrator(admin_id),
    CONSTRAINT backend_admin_student_student_fk FOREIGN KEY (student_id) REFERENCES Student(student_id)
) ENGINE=InnoDB;
