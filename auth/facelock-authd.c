#define _GNU_SOURCE

#include "facelock_protocol.h"

#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pwd.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <syslog.h>
#include <unistd.h>

#define REPLAY_CACHE_CAP 1024U
#define REPLAY_TTL_NS (60ULL * 1000000000ULL)
#define REQUEST_FUTURE_SKEW_NS (5ULL * 1000000000ULL)
#define RATE_UID_SLOTS 64U
#define RATE_TIMESTAMPS_MAX 100U

struct replay_entry {
    uint8_t nonce[FL_NONCE_SIZE];
    uint64_t expires_ns;
    int used;
};

struct rate_slot {
    uint32_t uid;
    uint64_t timestamps_ns[RATE_TIMESTAMPS_MAX];
    uint64_t last_seen_ns;
    size_t count;
    int used;
};

static volatile sig_atomic_t g_stop = 0;

static void on_signal(int sig)
{
    (void)sig;
    g_stop = 1;
}

static void daemon_audit(const struct fl_auth_config *cfg, uint32_t peer_uid,
                         uint32_t peer_pid, uint32_t target_uid,
                         const char *service, const char *outcome, uint32_t reason)
{
    if (!cfg->log_reason)
        return;
    openlog("facelock-authd", LOG_PID | LOG_NDELAY, LOG_AUTHPRIV);
    syslog(LOG_NOTICE, "peer_uid=%u peer_pid=%u target_uid=%u service=%s outcome=%s reason=%s",
           peer_uid, peer_pid, target_uid, service && *service ? service : "-",
           outcome, fl_reason_name(reason));
    closelog();
}

static int replay_check_and_insert(struct replay_entry cache[REPLAY_CACHE_CAP],
                                   const uint8_t nonce[FL_NONCE_SIZE], uint64_t now_ns)
{
    size_t free_idx = REPLAY_CACHE_CAP;
    size_t oldest_idx = 0;
    uint64_t oldest_exp = UINT64_MAX;

    for (size_t i = 0; i < REPLAY_CACHE_CAP; ++i) {
        if (cache[i].used && cache[i].expires_ns <= now_ns)
            cache[i].used = 0;
        if (cache[i].used) {
            if (memcmp(cache[i].nonce, nonce, FL_NONCE_SIZE) == 0)
                return -1; /* Replay detected */
            if (cache[i].expires_ns < oldest_exp) {
                oldest_exp = cache[i].expires_ns;
                oldest_idx = i;
            }
        } else if (free_idx == REPLAY_CACHE_CAP) {
            free_idx = i;
        }
    }

    size_t slot = (free_idx < REPLAY_CACHE_CAP) ? free_idx : oldest_idx;
    memcpy(cache[slot].nonce, nonce, FL_NONCE_SIZE);
    cache[slot].expires_ns = now_ns + REPLAY_TTL_NS;
    cache[slot].used = 1;
    return 0;
}

static int rate_limit_check(struct rate_slot slots[RATE_UID_SLOTS],
                            const struct fl_auth_config *cfg,
                            uint32_t uid, uint64_t now_ns)
{
    uint64_t window_ns = (uint64_t)cfg->rate_limit_window_s * 1000000000ULL;
    size_t cap = cfg->rate_limit_max;
    if (cap > RATE_TIMESTAMPS_MAX)
        cap = RATE_TIMESTAMPS_MAX;

    struct rate_slot *target = NULL;
    struct rate_slot *free_slot = NULL;
    struct rate_slot *lru_slot = &slots[0];
    for (size_t i = 0; i < RATE_UID_SLOTS; ++i) {
        if (slots[i].used && slots[i].uid == uid) {
            target = &slots[i];
            break;
        }
        if (!slots[i].used && !free_slot)
            free_slot = &slots[i];
        if (slots[i].used && (!lru_slot->used || slots[i].last_seen_ns < lru_slot->last_seen_ns))
            lru_slot = &slots[i];
    }

    if (!target) {
        target = free_slot ? free_slot : lru_slot;
        memset(target, 0, sizeof(*target));
        target->used = 1;
        target->uid = uid;
    }
    target->last_seen_ns = now_ns;

    size_t kept = 0;
    for (size_t i = 0; i < target->count; ++i) {
        if (now_ns >= target->timestamps_ns[i] && (now_ns - target->timestamps_ns[i]) <= window_ns)
            target->timestamps_ns[kept++] = target->timestamps_ns[i];
    }
    target->count = kept;

    if (target->count >= cap)
        return -1;

    target->timestamps_ns[target->count++] = now_ns;
    return 0;
}

static int check_secure_dir_chain(const char *path, int require_root_owner)
{
    if (!path || path[0] != '/')
        return -1;
    char buf[512];
    size_t len = strlen(path);
    if (len >= sizeof(buf))
        return -1;
    memcpy(buf, path, len + 1);

    /* Walk each parent directory component from deepest to root */
    for (;;) {
        char *slash = strrchr(buf, '/');
        if (!slash)
            break;
        if (slash == buf) {
            buf[1] = '\0';
        } else {
            *slash = '\0';
        }

        struct stat st;
        if (lstat(buf, &st) != 0 || !S_ISDIR(st.st_mode))
            return -1;
        if (require_root_owner) {
            if (st.st_uid != 0)
                return -1;
            if ((st.st_mode & (S_IWGRP | S_IWOTH)) != 0)
                return -1;
        } else {
            /* Allow sticky-bit /tmp in non-root test mode */
            if (!(st.st_mode & S_ISVTX)) {
                if ((st.st_mode & (S_IWGRP | S_IWOTH)) != 0)
                    return -1;
            }
        }

        if (strcmp(buf, "/") == 0)
            break;
    }
    return 0;
}

static int validate_request_timestamp(uint64_t req_ts_ns, uint64_t now_ns)
{
    if (req_ts_ns == 0)
        return -1;
    if (req_ts_ns > now_ns + REQUEST_FUTURE_SKEW_NS)
        return -1;
    if (now_ns > REPLAY_TTL_NS && req_ts_ns < now_ns - REPLAY_TTL_NS)
        return -1;
    return 0;
}

static int validate_resolved_exec(const char *path, int require_root_owner)
{
    char *resolved = realpath(path, NULL);
    if (!resolved)
        return -1;
    int rc = 0;
    if (check_secure_dir_chain(resolved, require_root_owner) != 0 ||
        fl_check_secure_file(resolved, require_root_owner, 1) != 0) {
        rc = -1;
    }
    free(resolved);
    return rc;
}

static int check_verifier_interpreter(const char *exec_path, int require_root_owner)
{
    int fd = open(exec_path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0)
        return -1;
    char hdr[256];
    ssize_t n = read(fd, hdr, sizeof(hdr) - 1);
    close(fd);
    if (n < 2)
        return -1;
    hdr[n] = '\0';

    if (hdr[0] != '#' || hdr[1] != '!')
        return 0; /* ELF binary or non-shebang executable */

    char *p = hdr + 2;
    while (*p == ' ' || *p == '\t')
        p++;
    char *end = p;
    while (*end && *end != ' ' && *end != '\t' && *end != '\n' && *end != '\r')
        end++;
    char sep = *end;
    *end = '\0';
    if (*p != '/')
        return -1;

    if (validate_resolved_exec(p, require_root_owner) != 0)
        return -1;

    const char *base = strrchr(p, '/');
    base = base ? base + 1 : p;
    if (strcmp(base, "env") == 0) {
        if (sep != ' ' && sep != '\t')
            return -1;
        char *arg = end + 1;
        while (*arg == ' ' || *arg == '\t')
            arg++;
        char *arg_end = arg;
        while (*arg_end && *arg_end != ' ' && *arg_end != '\t' && *arg_end != '\n' && *arg_end != '\r')
            arg_end++;
        *arg_end = '\0';
        if (*arg == '\0' || *arg == '-' || strchr(arg, '=') != NULL)
            return -1;
        if (*arg == '/')
            return validate_resolved_exec(arg, require_root_owner);
        static const char *const prefixes[2] = { "/usr/bin", "/bin" };
        for (size_t i = 0; i < 2; ++i) {
            char cand[512];
            int cn = snprintf(cand, sizeof(cand), "%s/%s", prefixes[i], arg);
            if (cn > 0 && (size_t)cn < sizeof(cand) && access(cand, X_OK) == 0)
                return validate_resolved_exec(cand, require_root_owner);
        }
        return -1;
    }

    return 0;
}

static int verify_models_and_manifest(const struct fl_auth_config *cfg, int running_as_root)
{
    static const char *const names[2] = {
        "face_detection_yunet_2023mar.onnx",
        "face_recognition_sface_2021dec.onnx"
    };
    if (check_secure_dir_chain(cfg->manifest_path, running_as_root) != 0 ||
        fl_check_secure_file(cfg->manifest_path, running_as_root, 1) != 0)
        return -1;
    if (check_secure_dir_chain(cfg->model_dir, running_as_root) != 0)
        return -1;
    for (size_t i = 0; i < 2; ++i) {
        char path[512];
        int n = snprintf(path, sizeof(path), "%s/%s", cfg->model_dir, names[i]);
        if (n < 0 || (size_t)n >= sizeof(path))
            return -1;
        if (check_secure_dir_chain(path, running_as_root) != 0 ||
            fl_check_secure_file(path, running_as_root, 1) != 0)
            return -1;
        if (fl_verify_manifest_entry(cfg->manifest_path, path, names[i]) != 0)
            return -1;
    }
    return 0;
}

static int map_reason_token(const char *tok, uint32_t *out_reason)
{
    if (strcmp(tok, "OK") == 0) { *out_reason = FL_REASON_OK; return 0; }
    if (strcmp(tok, "DISABLED") == 0) { *out_reason = FL_REASON_DISABLED; return 0; }
    if (strcmp(tok, "BAD_REQUEST") == 0) { *out_reason = FL_REASON_BAD_REQUEST; return 0; }
    if (strcmp(tok, "UID_INVALID") == 0) { *out_reason = FL_REASON_UID_INVALID; return 0; }
    if (strcmp(tok, "TEMPLATE_INVALID") == 0) { *out_reason = FL_REASON_TEMPLATE_INVALID; return 0; }
    if (strcmp(tok, "MODEL_INVALID") == 0) { *out_reason = FL_REASON_MODEL_INVALID; return 0; }
    if (strcmp(tok, "CAMERA_INVALID") == 0) { *out_reason = FL_REASON_CAMERA_INVALID; return 0; }
    if (strcmp(tok, "CAMERA_BUSY") == 0) { *out_reason = FL_REASON_CAMERA_BUSY; return 0; }
    if (strcmp(tok, "NO_MATCH") == 0) { *out_reason = FL_REASON_NO_MATCH; return 0; }
    if (strcmp(tok, "PAD_FAILED") == 0) { *out_reason = FL_REASON_PAD_FAILED; return 0; }
    if (strcmp(tok, "PAD_UNAVAILABLE") == 0) { *out_reason = FL_REASON_PAD_UNAVAILABLE; return 0; }
    if (strcmp(tok, "TIMEOUT") == 0) { *out_reason = FL_REASON_TIMEOUT; return 0; }
    if (strcmp(tok, "INTERNAL") == 0) { *out_reason = FL_REASON_INTERNAL; return 0; }
    return -1;
}

static void invoke_verifier(const struct fl_auth_config *cfg,
                            const struct fl_auth_request *req,
                            const char *template_path,
                            uint32_t timeout_ms,
                            struct fl_auth_response *res)
{
    int running_as_root = (geteuid() == 0);
    if (check_secure_dir_chain(cfg->verifier_exec, running_as_root) != 0 ||
        fl_check_secure_file(cfg->verifier_exec, running_as_root, 1) != 0 ||
        check_verifier_interpreter(cfg->verifier_exec, running_as_root) != 0 ||
        access(cfg->verifier_exec, X_OK) != 0) {
        res->result = FL_RESULT_DENY;
        res->pad_status = FL_PAD_UNAVAILABLE;
        res->reason = FL_REASON_INTERNAL;
        return;
    }

    int pipefd[2];
    if (pipe2(pipefd, O_CLOEXEC) != 0) {
        res->result = FL_RESULT_DENY;
        res->pad_status = FL_PAD_UNAVAILABLE;
        res->reason = FL_REASON_INTERNAL;
        return;
    }

    pid_t pid = fork();
    if (pid < 0) {
        close(pipefd[0]);
        close(pipefd[1]);
        res->result = FL_RESULT_DENY;
        res->pad_status = FL_PAD_UNAVAILABLE;
        res->reason = FL_REASON_INTERNAL;
        return;
    }

    if (pid == 0) {
        (void)setpgid(0, 0);
        close(pipefd[0]);
        if (dup2(pipefd[1], STDOUT_FILENO) < 0)
            _exit(127);
        close(pipefd[1]);
        int devnull = open("/dev/null", O_RDWR);
        if (devnull >= 0) {
            (void)dup2(devnull, STDIN_FILENO);
            if (devnull > 2)
                close(devnull);
        }

        char uid_str[32];
        char to_str[32];
        snprintf(uid_str, sizeof(uid_str), "%u", req->uid);
        snprintf(to_str, sizeof(to_str), "%u", timeout_ms);

        char *const argv_exec[] = {
            (char *)cfg->verifier_exec,
            (char *)"--uid", uid_str,
            (char *)"--template", (char *)template_path,
            (char *)"--model-dir", (char *)cfg->model_dir,
            (char *)"--camera", (char *)cfg->camera_device,
            (char *)"--timeout-ms", to_str,
            (char *)"--require-pad",
            NULL
        };
        char *const env_clean[] = {
            (char *)"PATH=/usr/bin:/bin",
            (char *)"PYTHONNOUSERSITE=1",
            (char *)"PYTHONDONTWRITEBYTECODE=1",
            NULL
        };
        execve(cfg->verifier_exec, argv_exec, env_clean);
        _exit(127);
    }

    (void)setpgid(pid, pid);
    close(pipefd[1]);
    char buf[256];
    size_t pos = 0;
    uint64_t deadline_ns = fl_monotonic_ns() + (uint64_t)timeout_ms * 1000000ULL;
    int timed_out = 0;

    int truncated = 0;
    for (;;) {
        uint64_t now = fl_monotonic_ns();
        if (now >= deadline_ns) {
            timed_out = 1;
            break;
        }
        int rem_ms = (int)((deadline_ns - now + 999999ULL) / 1000000ULL);
        struct pollfd pfd = { .fd = pipefd[0], .events = POLLIN, .revents = 0 };
        int prc = poll(&pfd, 1, rem_ms);
        if (prc < 0) {
            if (errno == EINTR)
                continue;
            break;
        }
        if (prc == 0) {
            timed_out = 1;
            break;
        }
        if (pos + 1 >= sizeof(buf)) {
            truncated = 1;
            break;
        }
        ssize_t n = read(pipefd[0], buf + pos, sizeof(buf) - 1 - pos);
        if (n < 0) {
            if (errno == EINTR)
                continue;
            break;
        }
        if (n == 0)
            break;
        pos += (size_t)n;
    }
    close(pipefd[0]);

    if (timed_out || truncated) {
        (void)kill(-pid, SIGKILL);
        (void)kill(pid, SIGKILL);
    }

    int status = 0;
    while (waitpid(pid, &status, 0) < 0 && errno == EINTR) {
    }

    if (timed_out) {
        res->result = FL_RESULT_DENY;
        res->pad_status = FL_PAD_NONE;
        res->reason = FL_REASON_TIMEOUT;
        return;
    }

    if (truncated || pos == 0 || !WIFEXITED(status) || WEXITSTATUS(status) != 0) {
        res->result = FL_RESULT_DENY;
        res->pad_status = FL_PAD_UNAVAILABLE;
        res->reason = FL_REASON_INTERNAL;
        return;
    }

    buf[pos] = '\0';
    if (pos > 0 && buf[pos - 1] == '\n')
        buf[--pos] = '\0';
    if (pos > 0 && buf[pos - 1] == '\r')
        buf[--pos] = '\0';

    if (strchr(buf, '\n') != NULL || strchr(buf, '\r') != NULL) {
        res->result = FL_RESULT_DENY;
        res->pad_status = FL_PAD_UNAVAILABLE;
        res->reason = FL_REASON_INTERNAL;
        return;
    }

    if (strcmp(buf, "ALLOW PAD_PASS") == 0) {
        /*
         * Fail closed: a plain-text verifier token is not authenticated
         * hardware PAD evidence. No genuine hardware-PAD authorization channel
         * exists in this release, so any PAD success claim is denied.
         * Unknown/missing/2D-only cameras, stale/malformed/synthetic evidence,
         * and forged verifier output all take this path.
         */
        res->result = FL_RESULT_DENY;
        res->pad_status = FL_PAD_UNAVAILABLE;
        res->reason = FL_REASON_PAD_UNAVAILABLE;
        return;
    }

    if (strncmp(buf, "DENY ", 5) == 0) {
        uint32_t r = FL_REASON_INTERNAL;
        if (map_reason_token(buf + 5, &r) == 0) {
            res->result = FL_RESULT_DENY;
            res->reason = r;
            res->pad_status = (r == FL_REASON_PAD_FAILED) ? FL_PAD_FAIL :
                              (r == FL_REASON_PAD_UNAVAILABLE) ? FL_PAD_UNAVAILABLE : FL_PAD_NONE;
            return;
        }
    }

    res->result = FL_RESULT_DENY;
    res->pad_status = FL_PAD_UNAVAILABLE;
    res->reason = FL_REASON_INTERNAL;
}

static void process_client_request(int cfd, const struct ucred *peer,
                                   const struct fl_auth_request *req,
                                   const struct fl_auth_config *cfg,
                                   struct replay_entry replay[REPLAY_CACHE_CAP],
                                   struct rate_slot rates[RATE_UID_SLOTS])
{
    int running_as_root = (geteuid() == 0);
    struct fl_auth_response res;
    memset(&res, 0, sizeof(res));
    res.magic = FL_PROTOCOL_MAGIC;
    res.version = FL_PROTOCOL_VERSION;
    res.message_type = FL_MSG_AUTH_RESPONSE;
    res.result = FL_RESULT_DENY;
    res.pad_status = FL_PAD_NONE;
    res.reason = FL_REASON_INTERNAL;
    memcpy(res.nonce, req->nonce, FL_NONCE_SIZE);

    uint64_t now_ns = fl_monotonic_ns();
    if (!fl_validate_request_bounds(req, cfg->min_uid) ||
        validate_request_timestamp(req->request_ts_ns, now_ns) != 0) {
        res.reason = FL_REASON_BAD_REQUEST;
        goto respond;
    }

    if (replay_check_and_insert(replay, req->nonce, now_ns) != 0) {
        res.reason = FL_REASON_REPLAY;
        goto respond;
    }

    if (rate_limit_check(rates, cfg, req->uid, now_ns) != 0) {
        res.reason = FL_REASON_RATE_LIMITED;
        goto respond;
    }

    if (!cfg->enabled) {
        res.reason = FL_REASON_DISABLED;
        goto respond;
    }

    if (!cfg->require_pad) {
        res.pad_status = FL_PAD_UNAVAILABLE;
        res.reason = FL_REASON_PAD_UNAVAILABLE;
        goto respond;
    }

    char pwbuf[4096];
    struct passwd pwd;
    struct passwd *pw = NULL;
    if (getpwuid_r((uid_t)req->uid, &pwd, pwbuf, sizeof(pwbuf), &pw) != 0 || !pw) {
        res.reason = FL_REASON_UID_INVALID;
        goto respond;
    }

    char tpl_path[512];
    int tn = snprintf(tpl_path, sizeof(tpl_path), "%s/%u.npz", cfg->template_dir, req->uid);
    if (tn < 0 || (size_t)tn >= sizeof(tpl_path) ||
        check_secure_dir_chain(tpl_path, running_as_root) != 0 ||
        fl_check_secure_file(tpl_path, running_as_root, 0) != 0) {
        res.reason = FL_REASON_TEMPLATE_INVALID;
        goto respond;
    }

    if (verify_models_and_manifest(cfg, running_as_root) != 0) {
        res.reason = FL_REASON_MODEL_INVALID;
        goto respond;
    }

    uint32_t eff_timeout = req->timeout_ms < cfg->timeout_ms ? req->timeout_ms : cfg->timeout_ms;
    invoke_verifier(cfg, req, tpl_path, eff_timeout, &res);

respond:
    res.response_ts_ns = fl_monotonic_ns();
    (void)fl_send_exact(cfd, &res, sizeof(res), 200);
    daemon_audit(cfg, (uint32_t)peer->uid, (uint32_t)peer->pid, req->uid,
                 req->service, "DENY", res.reason);
    shutdown(cfd, SHUT_RDWR);
    close(cfd);
}

static int prepare_secure_socket_dir(const char *socket_path, int running_as_root,
                                     int *out_dir_fd, char *out_base, size_t base_sz)
{
    if (!socket_path || socket_path[0] != '/')
        return -1;
    if (check_secure_dir_chain(socket_path, running_as_root) != 0)
        return -1;

    const char *slash = strrchr(socket_path, '/');
    if (!slash || slash[1] == '\0')
        return -1;
    if (strlen(slash + 1) >= base_sz)
        return -1;
    snprintf(out_base, base_sz, "%s", slash + 1);

    char parent[512];
    size_t plen = (size_t)(slash - socket_path);
    if (plen == 0) {
        snprintf(parent, sizeof(parent), "/");
    } else {
        if (plen >= sizeof(parent))
            return -1;
        memcpy(parent, socket_path, plen);
        parent[plen] = '\0';
    }

    int dir_fd = open(parent, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (dir_fd < 0)
        return -1;

    struct stat dir_st;
    if (fstat(dir_fd, &dir_st) != 0 || !S_ISDIR(dir_st.st_mode)) {
        close(dir_fd);
        return -1;
    }
    if (running_as_root && dir_st.st_uid != 0) {
        close(dir_fd);
        return -1;
    }
    if (!(dir_st.st_uid == 0 && (dir_st.st_mode & S_ISVTX)) &&
        (dir_st.st_mode & (S_IWGRP | S_IWOTH)) != 0) {
        close(dir_fd);
        return -1;
    }

    struct stat existing_st;
    if (fstatat(dir_fd, out_base, &existing_st, AT_SYMLINK_NOFOLLOW) == 0) {
        /* Never unlink non-sockets (symlinks, regular files, dirs) or foreign sockets */
        if (!S_ISSOCK(existing_st.st_mode) || (running_as_root && existing_st.st_uid != 0)) {
            close(dir_fd);
            return -1;
        }
        int probe = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
        if (probe < 0) {
            close(dir_fd);
            return -1;
        }
        struct sockaddr_un paddr;
        memset(&paddr, 0, sizeof(paddr));
        paddr.sun_family = AF_UNIX;
        if (strlen(socket_path) >= sizeof(paddr.sun_path)) {
            close(probe);
            close(dir_fd);
            return -1;
        }
        snprintf(paddr.sun_path, sizeof(paddr.sun_path), "%s", socket_path);
        int prc = connect(probe, (struct sockaddr *)&paddr, sizeof(paddr));
        int perr = errno;
        close(probe);
        if (prc == 0 || perr != ECONNREFUSED) {
            /* Live daemon listening or indeterminate state: refuse socket takeover */
            close(dir_fd);
            return -1;
        }
        struct stat recheck_st;
        if (fstatat(dir_fd, out_base, &recheck_st, AT_SYMLINK_NOFOLLOW) != 0 ||
            !S_ISSOCK(recheck_st.st_mode) ||
            recheck_st.st_dev != existing_st.st_dev ||
            recheck_st.st_ino != existing_st.st_ino ||
            unlinkat(dir_fd, out_base, 0) != 0) {
            close(dir_fd);
            return -1;
        }
    } else if (errno != ENOENT) {
        close(dir_fd);
        return -1;
    }

    *out_dir_fd = dir_fd;
    return 0;
}

static void cleanup_secure_socket(int dir_fd, const char *base, const struct stat *bound_st)
{
    if (dir_fd < 0)
        return;
    struct stat cur_st;
    if (fstatat(dir_fd, base, &cur_st, AT_SYMLINK_NOFOLLOW) == 0 &&
        S_ISSOCK(cur_st.st_mode) &&
        cur_st.st_dev == bound_st->st_dev &&
        cur_st.st_ino == bound_st->st_ino) {
        (void)unlinkat(dir_fd, base, 0);
    }
    close(dir_fd);
}

static void usage(const char *prog)
{
    fprintf(stderr, "Usage: %s [--config PATH] [--socket PATH] [--once]\n", prog);
}

int main(int argc, char **argv)
{
    const char *conf_path = FL_DEFAULT_CONFIG_PATH;
    const char *socket_override = NULL;
    int once = 0;

    for (int i = 1; i < argc; ++i) {
        if (strcmp(argv[i], "--config") == 0 && i + 1 < argc) {
            conf_path = argv[++i];
        } else if (strcmp(argv[i], "--socket") == 0 && i + 1 < argc) {
            socket_override = argv[++i];
        } else if (strcmp(argv[i], "--once") == 0) {
            once = 1;
        } else if (strcmp(argv[i], "--help") == 0 || strcmp(argv[i], "-h") == 0) {
            usage(argv[0]);
            return 0;
        } else {
            usage(argv[0]);
            return 2;
        }
    }

    struct fl_auth_config cfg;
    int running_as_root = (geteuid() == 0);
    if (fl_load_config(conf_path, &cfg, running_as_root) != 0) {
        fprintf(stderr, "facelock-authd: invalid or insecure config: %s\n", conf_path);
        return 1;
    }
    if (socket_override && *socket_override) {
        if (strlen(socket_override) >= sizeof(cfg.socket_path)) {
            fprintf(stderr, "facelock-authd: socket path too long\n");
            return 1;
        }
        snprintf(cfg.socket_path, sizeof(cfg.socket_path), "%s", socket_override);
    }

    struct sigaction sa;
    memset(&sa, 0, sizeof(sa));
    sa.sa_handler = on_signal;
    sigaction(SIGINT, &sa, NULL);
    sigaction(SIGTERM, &sa, NULL);
    signal(SIGPIPE, SIG_IGN);

    int dir_fd = -1;
    char sock_base[256];
    if (prepare_secure_socket_dir(cfg.socket_path, running_as_root, &dir_fd, sock_base, sizeof(sock_base)) != 0) {
        fprintf(stderr, "facelock-authd: insecure or existing socket path: %s\n", cfg.socket_path);
        return 1;
    }

    int lfd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    if (lfd < 0) {
        perror("socket");
        close(dir_fd);
        return 1;
    }

    struct sockaddr_un addr;
    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;
    if (strlen(cfg.socket_path) >= sizeof(addr.sun_path)) {
        fprintf(stderr, "facelock-authd: socket path too long\n");
        close(lfd);
        close(dir_fd);
        return 1;
    }
    snprintf(addr.sun_path, sizeof(addr.sun_path), "%s", cfg.socket_path);

    mode_t old_umask = umask(0077);
    if (bind(lfd, (struct sockaddr *)&addr, sizeof(addr)) != 0) {
        umask(old_umask);
        perror("bind");
        close(lfd);
        close(dir_fd);
        return 1;
    }
    umask(old_umask);
    if (fchmodat(dir_fd, sock_base, 0600, 0) != 0) {
        perror("fchmodat");
        close(lfd);
        close(dir_fd);
        return 1;
    }

    struct stat bound_st;
    if (fstatat(dir_fd, sock_base, &bound_st, AT_SYMLINK_NOFOLLOW) != 0 ||
        !S_ISSOCK(bound_st.st_mode)) {
        close(lfd);
        close(dir_fd);
        return 1;
    }

    if (listen(lfd, 16) != 0) {
        perror("listen");
        close(lfd);
        cleanup_secure_socket(dir_fd, sock_base, &bound_st);
        return 1;
    }

    struct replay_entry replay[REPLAY_CACHE_CAP];
    struct rate_slot rates[RATE_UID_SLOTS];
    memset(replay, 0, sizeof(replay));
    memset(rates, 0, sizeof(rates));

    enum { MAX_CONCURRENT_CLIENTS = 16, CLIENT_READ_TIMEOUT_MS = 500 };
    struct client_slot {
        int fd;
        uint64_t deadline_ns;
        struct ucred peer;
        uint8_t buf[sizeof(struct fl_auth_request)];
        size_t bytes_read;
    } clients[MAX_CONCURRENT_CLIENTS];
    for (size_t i = 0; i < MAX_CONCURRENT_CLIENTS; ++i)
        clients[i].fd = -1;

    while (!g_stop) {
        struct pollfd pfds[1 + MAX_CONCURRENT_CLIENTS];
        int slot_idx[1 + MAX_CONCURRENT_CLIENTS];
        nfds_t nfds = 0;

        size_t active = 0;
        for (size_t i = 0; i < MAX_CONCURRENT_CLIENTS; ++i) {
            if (clients[i].fd >= 0)
                active++;
        }

        if (active < MAX_CONCURRENT_CLIENTS) {
            pfds[nfds].fd = lfd;
            pfds[nfds].events = POLLIN;
            pfds[nfds].revents = 0;
            slot_idx[nfds] = -1;
            nfds++;
        }

        for (size_t i = 0; i < MAX_CONCURRENT_CLIENTS; ++i) {
            if (clients[i].fd >= 0) {
                pfds[nfds].fd = clients[i].fd;
                pfds[nfds].events = POLLIN;
                pfds[nfds].revents = 0;
                slot_idx[nfds] = (int)i;
                nfds++;
            }
        }

        int prc = poll(pfds, nfds, 50);
        if (prc < 0) {
            if (errno == EINTR)
                continue;
            break;
        }

        uint64_t now = fl_monotonic_ns();

        for (nfds_t p = 0; p < nfds; ++p) {
            int idx = slot_idx[p];
            if (idx < 0) {
                if (pfds[p].revents & POLLIN) {
                    int cfd = accept4(lfd, NULL, NULL, SOCK_CLOEXEC | SOCK_NONBLOCK);
                    if (cfd >= 0) {
                        struct ucred peer;
                        socklen_t peer_len = sizeof(peer);
                        if (getsockopt(cfd, SOL_SOCKET, SO_PEERCRED, &peer, &peer_len) != 0 ||
                            peer_len != sizeof(peer) ||
                            !fl_peer_is_authorized((uint32_t)peer.uid, (uint32_t)peer.gid,
                                                   (uint32_t)geteuid(), running_as_root)) {
                            daemon_audit(&cfg, peer_len == sizeof(peer) ? (uint32_t)peer.uid : 0,
                                         peer_len == sizeof(peer) ? (uint32_t)peer.pid : 0,
                                         0, "-", "DENY", FL_REASON_UNAUTHORIZED_PEER);
                            close(cfd);
                        } else {
                            int placed = 0;
                            for (size_t i = 0; i < MAX_CONCURRENT_CLIENTS; ++i) {
                                if (clients[i].fd < 0) {
                                    clients[i].fd = cfd;
                                    clients[i].deadline_ns = now + (uint64_t)CLIENT_READ_TIMEOUT_MS * 1000000ULL;
                                    clients[i].peer = peer;
                                    clients[i].bytes_read = 0;
                                    placed = 1;
                                    break;
                                }
                            }
                            if (!placed)
                                close(cfd);
                        }
                    }
                }
                continue;
            }

            if (clients[idx].fd < 0)
                continue;

            if (pfds[p].revents & (POLLIN | POLLERR | POLLHUP)) {
                ssize_t n = recv(clients[idx].fd,
                                 clients[idx].buf + clients[idx].bytes_read,
                                 sizeof(clients[idx].buf) - clients[idx].bytes_read,
                                 MSG_DONTWAIT);
                if (n > 0) {
                    clients[idx].bytes_read += (size_t)n;
                    if (clients[idx].bytes_read == sizeof(struct fl_auth_request)) {
                        int cfd = clients[idx].fd;
                        struct ucred peer = clients[idx].peer;
                        struct fl_auth_request req;
                        memcpy(&req, clients[idx].buf, sizeof(req));
                        clients[idx].fd = -1;
                        process_client_request(cfd, &peer, &req, &cfg, replay, rates);
                        if (once)
                            g_stop = 1;
                        continue;
                    }
                } else if (n == 0 || (errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR)) {
                    daemon_audit(&cfg, (uint32_t)clients[idx].peer.uid,
                                 (uint32_t)clients[idx].peer.pid,
                                 0, "-", "DENY", FL_REASON_BAD_REQUEST);
                    close(clients[idx].fd);
                    clients[idx].fd = -1;
                    continue;
                }
            }
        }

        now = fl_monotonic_ns();
        for (size_t i = 0; i < MAX_CONCURRENT_CLIENTS; ++i) {
            if (clients[i].fd >= 0 && now >= clients[i].deadline_ns) {
                daemon_audit(&cfg, (uint32_t)clients[i].peer.uid,
                             (uint32_t)clients[i].peer.pid,
                             0, "-", "DENY", FL_REASON_BAD_REQUEST);
                close(clients[i].fd);
                clients[i].fd = -1;
            }
        }
    }

    for (size_t i = 0; i < MAX_CONCURRENT_CLIENTS; ++i) {
        if (clients[i].fd >= 0)
            close(clients[i].fd);
    }
    close(lfd);
    cleanup_secure_socket(dir_fd, sock_base, &bound_st);
    return 0;
}
