#define _POSIX_C_SOURCE 200809L

#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include "facelock_protocol.h"

int main(void)
{
    struct fl_auth_request req;
    struct fl_auth_response res;

    memset(&req, 0, sizeof(req));
    req.magic = FL_PROTOCOL_MAGIC;
    req.version = FL_PROTOCOL_VERSION;
    req.message_type = FL_MSG_AUTH_REQUEST;
    req.uid = 1000;
    req.flags = 0;
    req.timeout_ms = 2500;
    req.request_ts_ns = 123456789ULL;
    memset(req.nonce, 0x5a, FL_NONCE_SIZE);
    snprintf(req.service, sizeof(req.service), "%s", "hyprlock");

    assert(fl_validate_request(&req, 1000));
    assert(!fl_validate_request(&req, 1001));
    assert(!fl_validate_request(&req, 0));

    /* Reject root or system UIDs */
    req.uid = 0;
    assert(!fl_validate_request_bounds(&req, 1000));
    req.uid = 999;
    assert(!fl_validate_request_bounds(&req, 1000));
    req.uid = 1000;
    assert(fl_validate_request_bounds(&req, 1000));

    /* Reject bad magic / flags / timeout / non-NUL service */
    req.magic = 0x12345678U;
    assert(!fl_validate_request(&req, 1000));
    req.magic = FL_PROTOCOL_MAGIC;

    req.flags = 1;
    assert(!fl_validate_request(&req, 1000));
    req.flags = 0;

    req.timeout_ms = 10;
    assert(!fl_validate_request(&req, 1000));
    req.timeout_ms = 2500;

    memset(&res, 0, sizeof(res));
    res.magic = FL_PROTOCOL_MAGIC;
    res.version = FL_PROTOCOL_VERSION;
    res.message_type = FL_MSG_AUTH_RESPONSE;
    res.result = FL_RESULT_DENY;
    res.reason = FL_REASON_PAD_UNAVAILABLE;
    res.pad_status = FL_PAD_UNAVAILABLE;
    memcpy(res.nonce, req.nonce, FL_NONCE_SIZE);
    assert(fl_validate_response(&res, &req));

    /* Mismatched nonce rejected */
    res.nonce[0] ^= 1;
    assert(!fl_validate_response(&res, &req));
    res.nonce[0] ^= 1;

    /* Invalid result rejected */
    res.result = 99;
    assert(!fl_validate_response(&res, &req));

    /* Deny-only protocol: legacy numeric ALLOW=1 is never a valid result. */
    res.result = 1;
    res.pad_status = FL_PAD_UNAVAILABLE;
    res.reason = FL_REASON_OK;
    assert(!fl_validate_response(&res, &req));

    res.pad_status = FL_PAD_PASS;
    res.reason = FL_REASON_NO_MATCH;
    assert(!fl_validate_response(&res, &req));

    res.result = FL_RESULT_DENY;
    assert(!fl_validate_response(&res, &req)); /* PAD_PASS is not evidence */

    res.pad_status = FL_PAD_UNAVAILABLE;
    res.reason = FL_REASON_OK;
    assert(fl_validate_response(&res, &req));

    /* Peer credential check */
    assert(fl_peer_is_authorized(0, 0, 0, 1));
    assert(!fl_peer_is_authorized(1000, 1000, 0, 1));
    assert(!fl_peer_is_authorized(0, 1000, 0, 1));

    /* SHA-256 test on a temporary file ("abc") */
    char tmp_path[] = "/tmp/facelock-sha-test-XXXXXX";
    int fd = mkstemp(tmp_path);
    assert(fd >= 0);
    assert(write(fd, "abc", 3) == 3);
    close(fd);
    char hex[65];
    assert(fl_sha256_file_hex(tmp_path, hex) == 0);
    assert(strcmp(hex, "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad") == 0);
    unlink(tmp_path);

    /* Config defaults and secure-file checks */
    struct fl_auth_config cfg;
    fl_config_defaults(&cfg);
    assert(cfg.enabled == 0);
    assert(cfg.require_pad == 1);
    assert(cfg.timeout_ms == FL_DEFAULT_TIMEOUT_MS);

    /* Reject overlong path in config instead of silently truncating */
    char cfg_path[] = "/tmp/facelock-cfg-test-XXXXXX";
    int cfd = mkstemp(cfg_path);
    assert(cfd >= 0);
    char long_path[300];
    memset(long_path, 'a', sizeof(long_path) - 1);
    long_path[0] = '/';
    long_path[sizeof(long_path) - 1] = '\0';
    dprintf(cfd, "socket_path = %s\n", long_path);
    close(cfd);
    assert(fl_load_config(cfg_path, &cfg, 0) != 0);
    unlink(cfg_path);

    return 0;
}
