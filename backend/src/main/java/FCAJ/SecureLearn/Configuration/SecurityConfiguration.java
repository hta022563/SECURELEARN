package FCAJ.SecureLearn.Configuration;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.annotation.Order;
import org.springframework.http.HttpMethod;
import org.springframework.security.config.Customizer;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.annotation.web.configuration.EnableWebSecurity;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.web.cors.CorsConfigurationSource;

import FCAJ.SecureLearn.Controller.CognitoLogoutHandler;
import org.springframework.security.oauth2.server.resource.web.authentication.BearerTokenAuthenticationFilter;
import software.amazon.awssdk.services.dynamodb.DynamoDbClient;

/**
 * Security configuration with two filter chains:
 *
 * 1. apiFilterChain  (Order 1) — matches /api/**
 *    - Validates Cognito-issued JWTs via the OAuth 2.0 Resource Server DSL
 *    - Extracts cognito:groups → ROLE_* authorities via CognitoJwtAuthenticationConverter
 *    - Enforces per-endpoint access rules (public / authenticated / instructor+admin)
 *    - Returns JSON 401/403 errors via ApiAuthenticationEntryPoint / ApiAccessDeniedHandler
 *    - CORS and CSRF-disable unchanged
 *
 * 2. webFilterChain  (Order 2) — all other paths
 *    - OAuth2 login with Cognito (unchanged)
 */
@Configuration
@EnableWebSecurity
public class SecurityConfiguration {

    private final CorsConfigurationSource corsConfigurationSource;
    private final CognitoJwtAuthenticationConverter cognitoJwtAuthenticationConverter;
    private final ApiAuthenticationEntryPoint apiAuthenticationEntryPoint;
    private final ApiAccessDeniedHandler apiAccessDeniedHandler;
    private final DynamoDbClient dynamoDbClient;

    public SecurityConfiguration(
            CorsConfigurationSource corsConfigurationSource,
            CognitoJwtAuthenticationConverter cognitoJwtAuthenticationConverter,
            ApiAuthenticationEntryPoint apiAuthenticationEntryPoint,
            ApiAccessDeniedHandler apiAccessDeniedHandler,
            DynamoDbClient dynamoDbClient) {
        this.corsConfigurationSource = corsConfigurationSource;
        this.cognitoJwtAuthenticationConverter = cognitoJwtAuthenticationConverter;
        this.apiAuthenticationEntryPoint = apiAuthenticationEntryPoint;
        this.apiAccessDeniedHandler = apiAccessDeniedHandler;
        this.dynamoDbClient = dynamoDbClient;
    }

    /**
     * Security filter chain for /api/** endpoints.
     * Validates Cognito JWTs and enforces role-based access control.
     */
    @Bean
    @Order(1)
    public SecurityFilterChain apiFilterChain(HttpSecurity http) throws Exception {
        http
            .securityMatcher("/api/**")
            .cors(cors -> cors.configurationSource(corsConfigurationSource))
            .csrf(csrf -> csrf.disable())
            .addFilterAfter(new RevocationFilter(dynamoDbClient,apiAuthenticationEntryPoint), BearerTokenAuthenticationFilter.class)
            

            // JWT resource server — validates tokens against Cognito JWKS
            .oauth2ResourceServer(oauth2 -> oauth2
                .jwt(jwt -> jwt.jwtAuthenticationConverter(cognitoJwtAuthenticationConverter))
            )

            // JSON error responses (no HTML pages)
            .exceptionHandling(ex -> ex
                .authenticationEntryPoint(apiAuthenticationEntryPoint)
                .accessDeniedHandler(apiAccessDeniedHandler)
            )

            // ----------------------------------------------------------------
            // Endpoint access rules (evaluated top-to-bottom, first match wins)
            // ----------------------------------------------------------------
            .authorizeHttpRequests(authz -> authz

                // Rule 1: CORS preflight — never requires a token
                .requestMatchers(HttpMethod.OPTIONS, "/api/**").permitAll()

                // Rules 2–3: auth endpoints — always public (register, login, refresh)
                .requestMatchers("/api/v1/auth/register").permitAll()
                .requestMatchers("/api/v1/auth/login").permitAll()
                .requestMatchers("/api/v1/auth/refresh").permitAll()
                .requestMatchers("/api/v1/auth/reset-password").permitAll()
                .requestMatchers("/api/v1/auth/forgot-password").permitAll()
                 .requestMatchers("/api/v1/auth/resend-otp").permitAll()
                 .requestMatchers("/api/v1/auth/otp").permitAll()
                // /api/v1/auth/logout and /api/v1/auth/me require a valid token (authenticated)

                // Upload pipeline — INSTRUCTOR or ADMIN only
                .requestMatchers(HttpMethod.POST, "/api/v1/upload/presign").hasAnyRole("INSTRUCTOR", "ADMIN")
                .requestMatchers(HttpMethod.POST, "/api/v1/upload/process").hasAnyRole("INSTRUCTOR", "ADMIN")
                .requestMatchers(HttpMethod.GET, "/api/v1/upload/status/*").hasAnyRole("INSTRUCTOR", "ADMIN")

                // Playback manifests use a short-lived signed token; playback URL issuance remains JWT-protected.
                .requestMatchers(HttpMethod.GET, "/api/v1/lesson/*/manifest").authenticated()
                .requestMatchers(HttpMethod.GET, "/api/v1/lesson/*/key").authenticated()
                .requestMatchers(HttpMethod.GET, "/api/v1/lesson/*/playback").authenticated()
                .requestMatchers(HttpMethod.GET, "/api/v1/lesson/*/segment/*").authenticated()

                // Lesson notes — any logged-in user; NoteService checks enrollment and ownership
                .requestMatchers("/api/v1/lesson/*/notes", "/api/v1/lesson/*/notes/*").authenticated()

                // Rules 4–5: public read endpoints
                .requestMatchers(HttpMethod.GET,  "/api/v1/allcourses").permitAll()
                .requestMatchers(HttpMethod.GET,  "/api/v1/course/search").permitAll()
                .requestMatchers(HttpMethod.GET,  "/api/v1/subject").permitAll()

                // Rules 4–6: authenticated read endpoints (any valid JWT)
                .requestMatchers(HttpMethod.GET,  "/api/v1/course/{courseId}/chapters").authenticated()
                .requestMatchers(HttpMethod.GET,  "/api/v1/chapter/{chapterId}/lessons").authenticated()
                .requestMatchers(HttpMethod.GET,  "/api/v1/lesson/{id}").authenticated()

                // Rules 7–9: course write — INSTRUCTOR or ADMIN only
                .requestMatchers(HttpMethod.POST,   "/api/v1/course").hasAnyRole("INSTRUCTOR", "ADMIN")
                .requestMatchers(HttpMethod.PUT,    "/api/v1/course/{id}").hasAnyRole("INSTRUCTOR", "ADMIN")
                .requestMatchers(HttpMethod.DELETE, "/api/v1/course/{id}").hasAnyRole("INSTRUCTOR", "ADMIN")
                .requestMatchers(HttpMethod.POST,   "/api/v1/subject").hasAnyRole("INSTRUCTOR", "ADMIN")
                .requestMatchers(HttpMethod.PUT,    "/api/v1/subject/{id}").hasAnyRole("INSTRUCTOR", "ADMIN")
                .requestMatchers(HttpMethod.DELETE, "/api/v1/subject/{id}").hasAnyRole("INSTRUCTOR", "ADMIN")

                // Rules 10–12: chapter write — INSTRUCTOR or ADMIN only
                .requestMatchers(HttpMethod.POST,   "/api/v1/chapter").hasAnyRole("INSTRUCTOR", "ADMIN")
                .requestMatchers(HttpMethod.PUT,    "/api/v1/chapter/{id}").hasAnyRole("INSTRUCTOR", "ADMIN")
                .requestMatchers(HttpMethod.DELETE, "/api/v1/chapter/{id}").hasAnyRole("INSTRUCTOR", "ADMIN")

                // Rules 13–15: lesson write — INSTRUCTOR or ADMIN only
                .requestMatchers(HttpMethod.POST,   "/api/v1/lesson").hasAnyRole("INSTRUCTOR", "ADMIN")
                .requestMatchers(HttpMethod.PUT,    "/api/v1/lesson/{id}").hasAnyRole("INSTRUCTOR", "ADMIN")
                .requestMatchers(HttpMethod.DELETE, "/api/v1/lesson/{id}").hasAnyRole("INSTRUCTOR", "ADMIN")

                //Rules 16: user management - ADMIN only
                .requestMatchers(HttpMethod.POST, "/api/v1/admin/register").hasRole("ADMIN")
                .requestMatchers(HttpMethod.POST, "/api/v1/admin/update").hasRole("ADMIN")
                .requestMatchers(HttpMethod.DELETE, "/api/v1/admin/delete").hasRole("ADMIN")
                .requestMatchers(HttpMethod.GET, "/api/v1/admin/user").hasRole("ADMIN")
                .requestMatchers(HttpMethod.GET, "/api/v1/enrollment/me").hasRole("STUDENT")
                // Rule 16: catch-all — any other /api/** requires authentication
                .requestMatchers(HttpMethod.POST,"/api/momo/ipn").permitAll()
                .anyRequest().authenticated()
            );

        return http.build();
    }

    /**
     * Security filter chain for web (non-API) endpoints.
     * Handles Cognito OAuth2 login for browser-based flows. Unchanged.
     */
    @Bean
    @Order(2)
    public SecurityFilterChain webFilterChain(HttpSecurity http) throws Exception {
        CognitoLogoutHandler cognitoLogoutHandler = new CognitoLogoutHandler();

        http
            .cors(cors -> cors.configurationSource(corsConfigurationSource))
            .csrf(Customizer.withDefaults())
            .authorizeHttpRequests(authz -> authz
                .requestMatchers("/").permitAll()
                // ALB target-group health check (ecs-template.yaml); only "UP"/"DOWN", no details
                .requestMatchers(HttpMethod.GET, "/actuator/health", "/actuator/health/liveness").permitAll()
                .anyRequest().authenticated()
            )
            .oauth2Login(Customizer.withDefaults())
            .logout(logout -> logout.logoutSuccessHandler(cognitoLogoutHandler));

        return http.build();
    }
}
