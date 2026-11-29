package FCAJ.SecureLearn.Service;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;

import FCAJ.SecureLearn.Model.Course;
import FCAJ.SecureLearn.Repositories.CourseRepo;
import FCAJ.SecureLearn.Repositories.EnrollmentRepo;
import FCAJ.SecureLearn.Response.MomoPaymentCreationResponse;
import java.lang.reflect.Proxy;
import java.time.LocalDateTime;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.http.ResponseEntity;

/**
 * Calls the REAL MoMo test environment (no database, no Spring context) to check that our
 * credentials and signature are accepted. Skipped unless MOMO_SANDBOX_TEST=true, so a normal
 * `mvn test` never hits the network. Credentials come from env vars, never from this file:
 *   MOMO_URL=https://test-payment.momo.vn  MOMO_PARTNER_CODE  MOMO_ACCESS_KEY  MOMO_SECRET_KEY
 */
@EnabledIfEnvironmentVariable(named = "MOMO_SANDBOX_TEST", matches = "true")
class MomoSandboxIT {

    @Test
    void createPaymentIsAcceptedBySandbox() {
        UUID courseId = UUID.randomUUID();
        Course course = new Course("Sandbox test course", "test", 10000, "instructor@example.com",
                LocalDateTime.now(), LocalDateTime.now());
        course.setId(courseId);

        CourseRepo courseRepo = stub(CourseRepo.class, Optional.of(course));
        EnrollmentService enrollmentService = new EnrollmentService(stub(EnrollmentRepo.class, Optional.empty()), courseRepo);

        MomoService momo = new MomoService(
                System.getenv("MOMO_URL"),
                System.getenv("MOMO_PARTNER_CODE"),
                System.getenv("MOMO_ACCESS_KEY"),
                System.getenv("MOMO_SECRET_KEY"),
                "http://localhost:3000/vi/student/courses",
                "http://localhost:8080/api/momo/ipn",
                courseRepo, enrollmentService);

        Map<String, String> emails = new HashMap<>();
        Map<String, UUID> courses = new HashMap<>();
        ResponseEntity<MomoPaymentCreationResponse> response =
                momo.createPaymentRequest(courseId, emails, courses, "student@example.com");

        MomoPaymentCreationResponse body = response.getBody();
        assertNotNull(body);
        System.out.println("MoMo resultCode=" + body.resultCode() + " message=" + body.message());
        System.out.println("payUrl=" + body.payUrl());
        assertEquals(0, body.resultCode(), body.message());
        assertNotNull(body.payUrl());
        assertEquals(1, emails.size(), "order should be pending until the IPN arrives");
    }

    /** Repository stand-in: Optional results get `optional`, booleans false, lists empty. */
    @SuppressWarnings("unchecked")
    private static <T> T stub(Class<T> type, Optional<?> optional) {
        return (T) Proxy.newProxyInstance(type.getClassLoader(), new Class<?>[] {type}, (proxy, method, args) -> {
            Class<?> r = method.getReturnType();
            if (r == Optional.class) return optional;
            if (r == boolean.class || r == Boolean.class) return false;
            if (List.class.isAssignableFrom(r)) return List.of();
            if (r == long.class || r == int.class) return 0;
            if (method.getName().equals("toString")) return type.getSimpleName() + "Stub";
            return null;
        });
    }
}
