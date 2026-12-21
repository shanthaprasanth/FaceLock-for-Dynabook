#define _GNU_SOURCE

#include "facelock_protocol.h"

#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pwd.h>
#include <security/pam_appl.h>
#include <security/pam_ext.h>
#include <security/pam_modules.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <syslog.h>
#include <unistd.h>

static void audit_log(pam_handle_t *pamh, int enabled, const char *service, const char *user,
                      uint32_t uid, const char *outcome, const char *reason)
{
    if (!enabled)
        return;
    pam_syslog(pamh, LOG_NOTICE, "service=%s user=%s uid=%u outcome=%s reason=%s",
               service ? service : "-", user ? user : "-", uid, outcome, reason);
}

static int shell_is_disabled(const char *shell)
{
    if (!shell || !*shell)
        return 1;
    const char *base = strrchr(shell, '/');
    base = base ? base + 1 : shell;
    return strcmp(base, "nologin") == 0 || strcmp(base, "false") == 0;
}

static int connect_with_timeout(const char *socket_path, int timeout_ms)
{
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    if (fd < 0)
        return -1;

    struct sockaddr_un addr;
    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;
    if (!socket_path || strlen(socket_path) >= sizeof(addr.sun_path)) {
        close(fd);
        errno = EINVAL;
        return -1;
    }
    snprintf(addr.sun_path, sizeof(addr.sun_path), "%s", socket_path);

    int rc = connect(fd, (struct sockaddr *)&addr, sizeof(addr));
    if (rc < 0 && errno == EINPROGRESS) {
        struct pollfd pfd = { .fd = fd, .events = POLLOUT, .revents = 0 };
        int prc = poll(&pfd, 1, timeout_ms > 0 ? timeout_ms : 100);
        if (prc <= 0) {
            close(fd);
            errno = (prc == 0) ? ETIMEDOUT : errno;
            return -1;
        }
        int so_err = 0;
        socklen_t slen = sizeof(so_err);
        if (getsockopt(fd, SOL_SOCKET, SO_ERROR, &so_err, &slen) != 0 || so_err != 0) {
            close(fd);
            errno = so_err ? so_err : ECONNREFUSED;
            return -1;
        }
    } else if (rc < 0) {
        int saved = errno;
        close(fd);
        errno = saved;
        return -1;
    }

    int flags = fcntl(fd, F_GETFL, 0);
    if (flags >= 0)
        (void)fcntl(fd, F_SETFL, flags & ~O_NONBLOCK);
    return fd;
}

static const char *resolve_config_path(int argc, const char **argv, int running_as_root)
{
    const char *conf_path = FL_DEFAULT_CONFIG_PATH;
    for (int i = 0; i < argc; ++i) {
        if (argv[i] && strncmp(argv[i], "conf=", 5) == 0) {
            const char *candidate = argv[i] + 5;
            if (running_as_root) {
                /* Root PAM must only read configuration inside /etc/facelock/ */
                if (strncmp(candidate, "/etc/facelock/", 14) == 0 && strstr(candidate, "..") == NULL)
                    conf_path = candidate;
                else
                    return NULL;
            } else {
                conf_path = candidate;
            }
        }
    }
    return conf_path;
}

PAM_EXTERN int pam_sm_authenticate(pam_handle_t *pamh, int flags, int argc, const char **argv)
{
    (void)flags;
    int running_as_root = (geteuid() == 0);
    const char *conf_path = resolve_config_path(argc, argv, running_as_root);
    if (!conf_path)
        return PAM_AUTH_ERR;

    struct fl_auth_config cfg;
    if (fl_load_config(conf_path, &cfg, running_as_root) != 0) {
        /* Fail closed: missing/insecure config never authorizes; if missing default, ignore */
        if (errno == ENOENT)
            return PAM_IGNORE;
        return PAM_AUTH_ERR;
    }

    if (!cfg.enabled)
        return PAM_IGNORE;

    if (!cfg.require_pad) {
        audit_log(pamh, cfg.log_reason, "facelock", "unknown", 0, "DENY", "pad_policy_disabled");
        return PAM_AUTH_ERR;
    }

    const char *user = NULL;
    if (pam_get_user(pamh, &user, NULL) != PAM_SUCCESS || !user || !*user)
        return PAM_AUTH_ERR;

    const void *svc_item = NULL;
    const char *service = "unknown";
    if (pam_get_item(pamh, PAM_SERVICE, &svc_item) == PAM_SUCCESS && svc_item)
        service = (const char *)svc_item;

    char pwbuf[4096];
    struct passwd pwd;
    struct passwd *pw = NULL;
    if (getpwnam_r(user, &pwd, pwbuf, sizeof(pwbuf), &pw) != 0 || !pw) {
        audit_log(pamh, cfg.log_reason, service, user, 0, "DENY", "unknown_user");
        return PAM_AUTH_ERR;
    }

    if (pw->pw_uid == 0 || (uint32_t)pw->pw_uid < cfg.min_uid || shell_is_disabled(pw->pw_shell)) {
        audit_log(pamh, cfg.log_reason, service, user, (uint32_t)pw->pw_uid, "DENY", "uid_ineligible");
        return PAM_AUTH_ERR;
    }

    struct fl_auth_request req;
    memset(&req, 0, sizeof(req));
    req.magic = FL_PROTOCOL_MAGIC;
    req.version = FL_PROTOCOL_VERSION;
    req.message_type = FL_MSG_AUTH_REQUEST;
    req.uid = (uint32_t)pw->pw_uid;
    req.flags = 0;
    req.timeout_ms = cfg.timeout_ms;
    req.request_ts_ns = fl_monotonic_ns();
    snprintf(req.service, sizeof(req.service), "%s", service);

    if (fl_random_bytes(req.nonce, sizeof(req.nonce)) != 0) {
        audit_log(pamh, cfg.log_reason, service, user, req.uid, "DENY", "rng_failed");
        return PAM_AUTH_ERR;
    }

    uint64_t deadline_ns = req.request_ts_ns + (uint64_t)cfg.timeout_ms * 1000000ULL;
    int fd = connect_with_timeout(cfg.socket_path, (int)cfg.timeout_ms);
    if (fd < 0) {
        /* Enabled but the privileged helper is unavailable must fail closed.
         * Returning PAM_IGNORE here would let an all-ignored stack succeed. */
        audit_log(pamh, cfg.log_reason, service, user, req.uid, "DENY", "helper_unavailable");
        return PAM_AUTH_ERR;
    }

    struct ucred peer;
    socklen_t peer_len = sizeof(peer);
    if (getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &peer, &peer_len) != 0 ||
        peer_len != sizeof(peer) ||
        !fl_peer_is_authorized((uint32_t)peer.uid, (uint32_t)peer.gid, (uint32_t)geteuid(), running_as_root)) {
        close(fd);
        audit_log(pamh, cfg.log_reason, service, user, req.uid, "DENY", "unauthorized_peer");
        return PAM_AUTH_ERR;
    }

    uint64_t now = fl_monotonic_ns();
    if (now >= deadline_ns) {
        close(fd);
        audit_log(pamh, cfg.log_reason, service, user, req.uid, "DENY", "timeout");
        return PAM_AUTH_ERR;
    }
    int rem_ms = (int)((deadline_ns - now + 999999ULL) / 1000000ULL);
    if (fl_send_exact(fd, &req, sizeof(req), rem_ms) != 0) {
        close(fd);
        audit_log(pamh, cfg.log_reason, service, user, req.uid, "DENY", "send_failed");
        return PAM_AUTH_ERR;
    }

    now = fl_monotonic_ns();
    if (now >= deadline_ns) {
        close(fd);
        audit_log(pamh, cfg.log_reason, service, user, req.uid, "DENY", "timeout");
        return PAM_AUTH_ERR;
    }
    rem_ms = (int)((deadline_ns - now + 999999ULL) / 1000000ULL);

    struct fl_auth_response res;
    memset(&res, 0, sizeof(res));
    if (fl_recv_exact(fd, &res, sizeof(res), rem_ms) != 0) {
        close(fd);
        audit_log(pamh, cfg.log_reason, service, user, req.uid, "DENY", "recv_failed");
        return PAM_AUTH_ERR;
    }
    close(fd);

    if (fl_monotonic_ns() > deadline_ns) {
        audit_log(pamh, cfg.log_reason, service, user, req.uid, "DENY", "deadline_exceeded");
        return PAM_AUTH_ERR;
    }

    if (!fl_validate_response(&res, &req)) {
        audit_log(pamh, cfg.log_reason, service, user, req.uid, "DENY", "invalid_response");
        return PAM_AUTH_ERR;
    }

    /* Deny-only release: no verified response can return PAM_SUCCESS. */
    audit_log(pamh, cfg.log_reason, service, user, req.uid, "DENY", fl_reason_name(res.reason));
    return PAM_AUTH_ERR;
}

PAM_EXTERN int pam_sm_setcred(pam_handle_t *pamh, int flags, int argc, const char **argv)
{
    (void)pamh; (void)flags; (void)argc; (void)argv;
    return PAM_IGNORE;
}

PAM_EXTERN int pam_sm_acct_mgmt(pam_handle_t *pamh, int flags, int argc, const char **argv)
{
    (void)pamh; (void)flags; (void)argc; (void)argv;
    return PAM_IGNORE;
}

PAM_EXTERN int pam_sm_open_session(pam_handle_t *pamh, int flags, int argc, const char **argv)
{
    (void)pamh; (void)flags; (void)argc; (void)argv;
    return PAM_IGNORE;
}

PAM_EXTERN int pam_sm_close_session(pam_handle_t *pamh, int flags, int argc, const char **argv)
{
    (void)pamh; (void)flags; (void)argc; (void)argv;
    return PAM_IGNORE;
}

PAM_EXTERN int pam_sm_chauthtok(pam_handle_t *pamh, int flags, int argc, const char **argv)
{
    (void)pamh; (void)flags; (void)argc; (void)argv;
    return PAM_IGNORE;
}
