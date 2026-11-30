package FCAJ.SecureLearn.Repositories;

import FCAJ.SecureLearn.Model.Note;
import java.util.List;
import java.util.Optional;
import java.util.UUID;
import org.springframework.data.repository.CrudRepository;
import org.springframework.stereotype.Repository;

@Repository
public interface NoteRepo extends CrudRepository<Note, UUID> {
    // Every query filters on owner, so a caller can only ever reach their own notes.
    List<Note> findByLessonIdAndOwner(UUID lessonId, String owner);

    Optional<Note> findByIdAndLessonIdAndOwner(UUID id, UUID lessonId, String owner);
}
