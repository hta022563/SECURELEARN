package FCAJ.SecureLearn.Service;

import FCAJ.SecureLearn.Model.Lesson;
import FCAJ.SecureLearn.Model.Note;
import FCAJ.SecureLearn.Repositories.LessonRepo;
import FCAJ.SecureLearn.Repositories.NoteRepo;
import FCAJ.SecureLearn.Response.NoteResponse;
import java.util.List;
import java.util.NoSuchElementException;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

@Service
public class NoteService {
    public static final int MAX_TEXT_LENGTH = 10_000;

    private final NoteRepo noteRepo;
    private final LessonRepo lessonRepo;
    private final CourseService courseService;
    private final EnrollmentService enrollmentService;

    public NoteService(NoteRepo noteRepo, LessonRepo lessonRepo,
            CourseService courseService, EnrollmentService enrollmentService) {
        this.noteRepo = noteRepo;
        this.lessonRepo = lessonRepo;
        this.courseService = courseService;
        this.enrollmentService = enrollmentService;
    }

    @Transactional(readOnly = true)
    public List<NoteResponse> getNotes(UUID lessonId, String email, boolean isStudent) {
        checkAccess(lessonId, email, isStudent);
        return noteRepo.findByLessonIdAndOwner(lessonId, email).stream()
                .map(NoteResponse::from)
                .toList();
    }

    @Transactional
    public NoteResponse addNote(UUID lessonId, String email, boolean isStudent, String text) {
        if (text == null || text.isBlank()) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Note text must not be empty");
        }
        if (text.length() > MAX_TEXT_LENGTH) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST,
                    "Note text must be at most " + MAX_TEXT_LENGTH + " characters");
        }
        Lesson lesson = checkAccess(lessonId, email, isStudent);
        return NoteResponse.from(noteRepo.save(new Note(text, lesson, email)));
    }

    @Transactional
    public void deleteNote(UUID lessonId, UUID noteId, String email, boolean isStudent) {
        checkAccess(lessonId, email, isStudent);
        // Same 404 whether the note doesn't exist, is on another lesson, or belongs to someone else,
        // so a caller can't probe for other users' note ids.
        Note note = noteRepo.findByIdAndLessonIdAndOwner(noteId, lessonId, email)
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND,
                        "No note " + noteId + " on lesson " + lessonId));
        noteRepo.delete(note);
    }

    /**
     * Lesson must exist, and a student must be enrolled in its course (same rule as playback).
     * Instructors and admins skip the enrollment check; they still only see their own notes.
     */
    private Lesson checkAccess(UUID lessonId, String email, boolean isStudent) {
        Lesson lesson = lessonRepo.findById(lessonId)
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND,
                        "No lesson found with id " + lessonId));
        if (isStudent) {
            UUID courseId;
            try {
                courseId = courseService.getCourseByLessonId(lessonId).getId();
            } catch (NoSuchElementException e) {
                throw new ResponseStatusException(HttpStatus.NOT_FOUND, e.getMessage());
            }
            if (!enrollmentService.isEnrolledInCourse(email, courseId)) {
                throw new ResponseStatusException(HttpStatus.FORBIDDEN,
                        "You must be enrolled in the course to use notes on this lesson");
            }
        }
        return lesson;
    }
}
