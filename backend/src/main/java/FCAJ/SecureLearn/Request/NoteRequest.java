package FCAJ.SecureLearn.Request;

/**
 * Body of POST /api/v1/lesson/{lessonId}/notes. Only the text: the lesson comes from the path
 * and the owner from the JWT.
 */
public class NoteRequest {
    String text;

    public NoteRequest() {
    }

    public String getText() {
        return text;
    }

    public void setText(String text) {
        this.text = text;
    }
}
