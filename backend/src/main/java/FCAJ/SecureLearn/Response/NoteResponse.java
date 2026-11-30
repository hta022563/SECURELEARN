package FCAJ.SecureLearn.Response;

import FCAJ.SecureLearn.Model.Note;
import java.util.UUID;

/** What the notes API returns, instead of the entity (whose lazy Lesson would drag in the whole course). */
public record NoteResponse(UUID id, String text, UUID lessonId) {

    public static NoteResponse from(Note note) {
        // getId() on a lazy proxy doesn't hit the database
        return new NoteResponse(note.getId(), note.getText(), note.getLesson().getId());
    }
}
