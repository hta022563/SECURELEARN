-- Lesson notes (Model/Note.java, /api/v1/lesson/{lessonId}/notes).
-- ECS and Lambda run with spring.jpa.hibernate.ddl-auto=none, so run this once on the RDS database
-- before deploying (local docker-compose creates the table itself via ddl-auto=update).
-- Safe to run twice.

CREATE TABLE IF NOT EXISTS note (
    id        UUID         PRIMARY KEY,
    text      TEXT         NOT NULL,
    lesson_id UUID         NOT NULL REFERENCES lesson (id) ON DELETE CASCADE,
    owner     VARCHAR(255) NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_note_lesson_owner ON note (lesson_id, owner);
