package FCAJ.SecureLearn.Controller;

import FCAJ.SecureLearn.Request.NoteRequest;
import FCAJ.SecureLearn.Response.NoteResponse;
import FCAJ.SecureLearn.Service.AuthService;
import FCAJ.SecureLearn.Service.NoteService;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.springframework.context.annotation.Profile;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/** A user's own notes on a lesson. The owner is always the caller (from the JWT). */
@RestController
@RequestMapping("/api/v1/lesson/{lessonId}/notes")
@Profile("course")
public class NoteController {
    private final NoteService noteService;
    private final AuthService authService;

    public NoteController(NoteService noteService, AuthService authService) {
        this.noteService = noteService;
        this.authService = authService;
    }

    /** GET /api/v1/lesson/{lessonId}/notes: the caller's notes on this lesson. */
    @GetMapping
    public ResponseEntity<List<NoteResponse>> getNotes(@PathVariable UUID lessonId,
            @AuthenticationPrincipal Jwt jwt) {
        return ResponseEntity.ok(noteService.getNotes(lessonId, emailOf(jwt), isStudent(jwt)));
    }

    /** POST /api/v1/lesson/{lessonId}/notes, body {"text": "..."}. */
    @PostMapping
    public ResponseEntity<NoteResponse> addNote(@PathVariable UUID lessonId,
            @RequestBody NoteRequest request, @AuthenticationPrincipal Jwt jwt) {
        NoteResponse created = noteService.addNote(lessonId, emailOf(jwt), isStudent(jwt), request.getText());
        return ResponseEntity.status(HttpStatus.CREATED).body(created);
    }

    /** DELETE /api/v1/lesson/{lessonId}/notes/{noteId}: only the note's owner can delete it. */
    @DeleteMapping("/{noteId}")
    public ResponseEntity<?> deleteNote(@PathVariable UUID lessonId, @PathVariable UUID noteId,
            @AuthenticationPrincipal Jwt jwt) {
        noteService.deleteNote(lessonId, noteId, emailOf(jwt), isStudent(jwt));
        return ResponseEntity.ok(Map.of("success", "Note deleted successfully"));
    }

    private String emailOf(Jwt jwt) {
        return authService.getEmailByUsername(jwt.getClaimAsString("username"));
    }

    private boolean isStudent(Jwt jwt) {
        List<String> groups = jwt.getClaimAsStringList("cognito:groups");
        return groups != null && groups.stream().anyMatch(g -> g.equalsIgnoreCase("Student"));
    }
}
