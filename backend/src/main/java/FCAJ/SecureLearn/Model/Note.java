package FCAJ.SecureLearn.Model;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import static jakarta.persistence.FetchType.LAZY;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.JoinColumn;
import jakarta.persistence.ManyToOne;
import jakarta.persistence.Table;
import java.util.UUID;
import org.hibernate.annotations.OnDelete;
import org.hibernate.annotations.OnDeleteAction;

/**
 * A student's private note on a lesson.
 *
 * One-way link (Note -> Lesson): Lesson has no List<Note>, so notes never end up in the
 * course/chapter/lesson JSON. Controllers return NoteResponse, never this entity.
 */
@Entity
@Table(indexes = @Index(name = "idx_note_lesson_owner", columnList = "lesson_id, owner"))
public class Note {
    @Id
    @GeneratedValue(strategy = GenerationType.UUID)
    private UUID id;

    @Column(nullable = false, columnDefinition = "TEXT")
    private String text;

    // ON DELETE CASCADE in the FK: deleting a lesson removes its notes instead of failing the delete.
    @ManyToOne(fetch = LAZY, optional = false)
    @JoinColumn(name = "lesson_id", nullable = false)
    @OnDelete(action = OnDeleteAction.CASCADE)
    private Lesson lesson;

    /** Email of the user who wrote the note, taken from the JWT, never from the request body. */
    @Column(nullable = false)
    private String owner;

    public Note() {
    }

    public Note(String text, Lesson lesson, String owner) {
        this.text = text;
        this.lesson = lesson;
        this.owner = owner;
    }

    public UUID getId() {
        return id;
    }

    public String getText() {
        return text;
    }

    public void setText(String text) {
        this.text = text;
    }

    public Lesson getLesson() {
        return lesson;
    }

    public String getOwner() {
        return owner;
    }
}
