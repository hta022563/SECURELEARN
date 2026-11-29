/*
 * Click nbfs://nbhost/SystemFileSystem/Templates/Licenses/license-default.txt to change this license
 * Click nbfs://nbhost/SystemFileSystem/Templates/Classes/Class.java to edit this template
 */
package FCAJ.SecureLearn.Configuration;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.security.oauth2.server.resource.InvalidBearerTokenException;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationToken;
import org.springframework.security.web.AuthenticationEntryPoint;
import org.springframework.web.filter.OncePerRequestFilter;
import software.amazon.awssdk.services.dynamodb.DynamoDbClient;
import software.amazon.awssdk.services.dynamodb.model.AttributeValue;
import software.amazon.awssdk.services.dynamodb.model.GetItemRequest;
import software.amazon.awssdk.services.dynamodb.model.GetItemResponse;

/**
 *
 * @author ngoct
 */
public class RevocationFilter extends OncePerRequestFilter {
    DynamoDbClient dynamoClient;
    ApiAuthenticationEntryPoint apiAuth;
    
    public record cacheTime (long revokedAt, long cachedUntilMilis){};
    ConcurrentHashMap<String , cacheTime> cache = new ConcurrentHashMap<>();
    public RevocationFilter(DynamoDbClient dynamoClient, ApiAuthenticationEntryPoint apiAuth) {
        this.dynamoClient = dynamoClient;
        this.apiAuth = apiAuth;
    }
    
    private long lookup(String sub){
        long revokedAt;
        try{
        // containsKey/get, not contains(): ConcurrentHashMap.contains() searches the VALUES
        cacheTime cached = cache.get(sub);
        if (cached != null && cached.cachedUntilMilis() > System.currentTimeMillis()){
            return cached.revokedAt();
        }
        GetItemResponse response = dynamoClient.getItem(GetItemRequest.builder().tableName("RevokedUsers").key(Map.of("sub",AttributeValue.fromS(sub))).build());
        if(response.hasItem()){
           revokedAt = Long.parseLong(response.item().get("revokedAt").n());
        }else {
            revokedAt = -1;
        }
        cache.put(sub, new cacheTime(revokedAt, System.currentTimeMillis() + 5000));
        return revokedAt;
        }catch (Exception e){
            // Fail open: a DynamoDB problem must not log everyone out, but make it visible
            logger.warn("RevokedUsers lookup failed for sub " + sub + ", allowing request", e);
            return -1;
        }
    }

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain filterChain) throws ServletException, IOException {
       Authentication auth = SecurityContextHolder.getContext().getAuthentication();
       if(!(auth instanceof JwtAuthenticationToken jwtAuth)){
           filterChain.doFilter(request,response);
           return;
       }
       Jwt jwt = jwtAuth.getToken();
       String sub = jwt.getSubject();
       long iat = jwt.getIssuedAt().getEpochSecond();
       long revokedAt = lookup(sub);
       if(revokedAt >= 0 && iat <= revokedAt){
           SecurityContextHolder.clearContext();
           apiAuth.commence(request,response, new InvalidBearerTokenException("Token revoked"));
           return;
       }
       // Not revoked: pass the request on to the rest of the chain and the controller
       filterChain.doFilter(request, response);
    }
    
}
