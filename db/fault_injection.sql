-- Test-only table used to demonstrate the retry and failure paths (T9, T10).
-- It is not part of the business schema. The application reads it only when
-- ENABLE_FAULT_INJECTION is set to "true".

CREATE TABLE fault_injection (
    registration_id VARCHAR(40) NOT NULL,
    function_name   VARCHAR(40) NOT NULL,
    mode            VARCHAR(16) NOT NULL CHECK (mode IN ('TRANSIENT_ONCE', 'PERMANENT')),
    remaining       SMALLINT    NOT NULL DEFAULT 1,
    PRIMARY KEY (registration_id, function_name)
);
