package io.ontomato.dataengine.config;

import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;

import io.ontomato.dataengine.core.bean.R;
import io.ontomato.dataengine.core.utils.LoginCipherDecryptException;

/**
 * Translates RSA key rotation / ciphertext decryption mismatches into a machine-readable R envelope
 * so clients can refresh GET /sso/publicKey and retry once.
 */
@Order(Ordered.HIGHEST_PRECEDENCE)
@RestControllerAdvice(basePackages = { "io.ontomato.dataengine" })
public class AuthExceptionAdvice {

    @ExceptionHandler(LoginCipherDecryptException.class)
    public ResponseEntity<R<String>> handleLoginCipherDecrypt(LoginCipherDecryptException exception) {
        return ResponseEntity.ok(new R<>(
                false,
                LoginCipherDecryptException.CODE,
                exception.getMessage(),
                LoginCipherDecryptException.ERROR_MARKER));
    }
}
