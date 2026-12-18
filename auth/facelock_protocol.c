#define _POSIX_C_SOURCE 200809L

#include "facelock_protocol.h"

#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/random.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

_Static_assert(sizeof(struct fl_auth_request) <= FL_MAX_MESSAGE_SIZE, "request too large");
_Static_assert(sizeof(struct fl_auth_response) <= FL_MAX_MESSAGE_SIZE, "response too large");

static int nonce_valid(const uint8_t *nonce)
{
    uint8_t value = 0;
    for (unsigned int i = 0; i < FL_NONCE_SIZE; ++i)
        value |= nonce[i];
    return value != 0;
}

static int nonce_equal(const uint8_t *a, const uint8_t *b)
{
    volatile uint8_t difference = 0;
    for (unsigned int i = 0; i < FL_NONCE_SIZE; ++i)
        difference |= (uint8_t)(a[i] ^ b[i]);
    return difference == 0;
}

static int valid_service_field(const char *service, size_t max_len)
{
    size_t i = 0;
    for (; i < max_len; ++i) {
        if (service[i] == '\0')
            return 1;
        unsigned char c = (unsigned char)service[i];
        if (!(isalnum(c) || c == '_' || c == '-' || c == '.'))
            return 0;
    }
    return 0; /* Must be NUL-terminated inside buffer */
}

int fl_validate_request_bounds(const struct fl_auth_request *request, uint32_t min_uid)
{
    if (!request || min_uid == 0)
        return 0;
    if (request->magic != FL_PROTOCOL_MAGIC)
        return 0;
    if (request->version != FL_PROTOCOL_VERSION)
        return 0;
    if (request->message_type != FL_MSG_AUTH_REQUEST)
        return 0;
    if (request->uid == 0 || request->uid < min_uid)
        return 0;
    if (request->flags != 0)
        return 0;
    if (request->timeout_ms < FL_MIN_TIMEOUT_MS || request->timeout_ms > FL_MAX_TIMEOUT_MS)
        return 0;
    if (!valid_service_field(request->service, FL_SERVICE_NAME_SIZE))
        return 0;
    return nonce_valid(request->nonce);
}

int fl_validate_request(const struct fl_auth_request *request, uint32_t expected_uid)
{
    if (!fl_validate_request_bounds(request, 1U))
        return 0;
    if (expected_uid == 0 || request->uid != expected_uid)
        return 0;
    return 1;
}

int fl_validate_response(const struct fl_auth_response *response, const struct fl_auth_request *request)
{
    if (!response || !request)
        return 0;
    if (response->magic != FL_PROTOCOL_MAGIC)
        return 0;
    if (response->version != FL_PROTOCOL_VERSION)
        return 0;
    if (response->message_type != FL_MSG_AUTH_RESPONSE)
        return 0;
    if (response->result != FL_RESULT_ALLOW && response->result != FL_RESULT_DENY)
        return 0;
    if (response->pad_status > FL_PAD_PASS)
        return 0;
    if (response->reason > FL_REASON_INTERNAL)
        return 0;
    /* Fail-closed invariant: ALLOW is valid ONLY with PAD_PASS and REASON_OK */
    if (response->result == FL_RESULT_ALLOW) {
        if (response->pad_status != FL_PAD_PASS || response->reason != FL_REASON_OK)
            return 0;
    }
    if (!nonce_valid(response->nonce) || !nonce_valid(request->nonce))
        return 0;
    return nonce_equal(response->nonce, request->nonce);
}

uint64_t fl_monotonic_ns(void)
{
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0)
        return 0;
    return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
}

int fl_random_bytes(uint8_t *buf, size_t len)
{
    size_t off = 0;
    while (off < len) {
        ssize_t n = getrandom(buf + off, len - off, 0);
        if (n < 0) {
            if (errno == EINTR)
                continue;
            return -1;
        }
        off += (size_t)n;
    }
    return 0;
}

static int wait_fd(int fd, short events, uint64_t deadline_ns)
{
    for (;;) {
        uint64_t now = fl_monotonic_ns();
        if (now >= deadline_ns) {
            errno = ETIMEDOUT;
            return -1;
        }
        uint64_t rem_ms = (deadline_ns - now + 999999ULL) / 1000000ULL;
        int timeout = rem_ms > 60000ULL ? 60000 : (int)rem_ms;
        struct pollfd pfd = { .fd = fd, .events = events, .revents = 0 };
        int rc = poll(&pfd, 1, timeout);
        if (rc < 0) {
            if (errno == EINTR)
                continue;
            return -1;
        }
        if (rc == 0) {
            errno = ETIMEDOUT;
            return -1;
        }
        if (pfd.revents & (POLLERR | POLLHUP | POLLNVAL)) {
            if (!(pfd.revents & events)) {
                errno = ECONNRESET;
                return -1;
            }
        }
        return 0;
    }
}

int fl_send_exact(int fd, const void *buf, size_t len, int timeout_ms)
{
    const uint8_t *p = (const uint8_t *)buf;
    size_t off = 0;
    uint64_t deadline_ns = fl_monotonic_ns() + (uint64_t)(timeout_ms > 0 ? timeout_ms : 1) * 1000000ULL;

    while (off < len) {
        if (wait_fd(fd, POLLOUT, deadline_ns) != 0)
            return -1;
        ssize_t n = send(fd, p + off, len - off, MSG_NOSIGNAL);
        if (n < 0) {
            if (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK)
                continue;
            return -1;
        }
        if (n == 0) {
            errno = ECONNRESET;
            return -1;
        }
        off += (size_t)n;
    }
    return 0;
}

int fl_recv_exact(int fd, void *buf, size_t len, int timeout_ms)
{
    uint8_t *p = (uint8_t *)buf;
    size_t off = 0;
    uint64_t deadline_ns = fl_monotonic_ns() + (uint64_t)(timeout_ms > 0 ? timeout_ms : 1) * 1000000ULL;

    while (off < len) {
        if (wait_fd(fd, POLLIN, deadline_ns) != 0)
            return -1;
        ssize_t n = recv(fd, p + off, len - off, 0);
        if (n < 0) {
            if (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK)
                continue;
            return -1;
        }
        if (n == 0) {
            errno = ECONNRESET;
            return -1;
        }
        off += (size_t)n;
    }
    return 0;
}

int fl_peer_is_authorized(uint32_t peer_uid, uint32_t peer_gid, uint32_t expected_uid, int require_root_gid)
{
    if (peer_uid != expected_uid)
        return 0;
    if (require_root_gid && peer_gid != 0)
        return 0;
    return 1;
}

static void copy_str(char *dst, size_t dst_sz, const char *src)
{
    if (dst_sz == 0)
        return;
    snprintf(dst, dst_sz, "%s", src ? src : "");
}

static int copy_str_checked(char *dst, size_t dst_sz, const char *src)
{
    if (!dst || dst_sz == 0 || !src || !*src)
        return -1;
    size_t len = strlen(src);
    if (len >= dst_sz)
        return -1;
    memcpy(dst, src, len + 1);
    return 0;
}

void fl_config_defaults(struct fl_auth_config *cfg)
{
    memset(cfg, 0, sizeof(*cfg));
    cfg->enabled = 0;
    cfg->require_pad = 1;
    cfg->log_reason = 1;
    cfg->timeout_ms = FL_DEFAULT_TIMEOUT_MS;
    cfg->min_uid = FL_DEFAULT_MIN_UID;
    cfg->rate_limit_max = 5U;
    cfg->rate_limit_window_s = 60U;
    copy_str(cfg->socket_path, sizeof(cfg->socket_path), FL_DEFAULT_SOCKET_PATH);
    copy_str(cfg->template_dir, sizeof(cfg->template_dir), FL_DEFAULT_TEMPLATE_DIR);
    copy_str(cfg->model_dir, sizeof(cfg->model_dir), FL_DEFAULT_MODEL_DIR);
    copy_str(cfg->manifest_path, sizeof(cfg->manifest_path), FL_DEFAULT_MANIFEST_PATH);
    copy_str(cfg->camera_device, sizeof(cfg->camera_device), FL_DEFAULT_CAMERA_PATH);
    copy_str(cfg->verifier_exec, sizeof(cfg->verifier_exec), FL_DEFAULT_VERIFIER_PATH);
}

int fl_check_secure_file(const char *path, int require_root_owner, int allow_group_read)
{
    struct stat st;
    if (!path || !path[0])
        return -1;
    if (lstat(path, &st) != 0)
        return -1;
    if (!S_ISREG(st.st_mode))
        return -1;
    if (require_root_owner && st.st_uid != 0)
        return -1;
    if ((st.st_mode & (S_IWGRP | S_IWOTH)) != 0)
        return -1;
    if (!allow_group_read && (st.st_mode & (S_IRGRP | S_IROTH | S_IXOTH)) != 0)
        return -1;
    return 0;
}

static char *trim_ws(char *s)
{
    while (*s && isspace((unsigned char)*s))
        s++;
    size_t n = strlen(s);
    while (n > 0 && isspace((unsigned char)s[n - 1]))
        s[--n] = '\0';
    return s;
}

static int parse_bool(const char *val, int *out)
{
    if (strcmp(val, "true") == 0 || strcmp(val, "1") == 0 || strcmp(val, "yes") == 0) {
        *out = 1;
        return 1;
    }
    if (strcmp(val, "false") == 0 || strcmp(val, "0") == 0 || strcmp(val, "no") == 0) {
        *out = 0;
        return 1;
    }
    return 0;
}

static int parse_u32(const char *val, uint32_t *out)
{
    if (!val || !*val)
        return 0;
    char *end = NULL;
    errno = 0;
    unsigned long v = strtoul(val, &end, 10);
    if (errno != 0 || end == val || *end != '\0' || v > 0xFFFFFFFFUL)
        return 0;
    *out = (uint32_t)v;
    return 1;
}

int fl_load_config(const char *path, struct fl_auth_config *cfg, int require_root_owner)
{
    if (!cfg)
        return -1;
    fl_config_defaults(cfg);
    if (!path || !path[0])
        return -1;

    int fd = open(path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0)
        return -1;

    struct stat st;
    if (fstat(fd, &st) != 0 ||
        !S_ISREG(st.st_mode) ||
        (require_root_owner && st.st_uid != 0) ||
        (st.st_mode & (S_IWGRP | S_IWOTH)) != 0) {
        close(fd);
        return -1;
    }

    FILE *fp = fdopen(fd, "r");
    if (!fp) {
        close(fd);
        return -1;
    }

    char line[512];
    while (fgets(line, sizeof(line), fp) != NULL) {
        size_t raw_len = strlen(line);
        if (raw_len == sizeof(line) - 1 && line[raw_len - 1] != '\n' && !feof(fp)) {
            fclose(fp);
            return -1;
        }
        char *hash = strchr(line, '#');
        if (hash)
            *hash = '\0';
        char *s = trim_ws(line);
        if (*s == '\0' || (*s == '[' && s[strlen(s) - 1] == ']'))
            continue;
        char *eq = strchr(s, '=');
        if (!eq) {
            fclose(fp);
            return -1;
        }
        *eq = '\0';
        char *key = trim_ws(s);
        char *val = trim_ws(eq + 1);
        size_t vlen = strlen(val);
        if (vlen >= 2 && ((val[0] == '"' && val[vlen - 1] == '"') ||
                          (val[0] == '\'' && val[vlen - 1] == '\''))) {
            val[vlen - 1] = '\0';
            val++;
        }

        if (strcmp(key, "enabled") == 0) {
            if (!parse_bool(val, &cfg->enabled)) { fclose(fp); return -1; }
        } else if (strcmp(key, "require_pad") == 0) {
            if (!parse_bool(val, &cfg->require_pad)) { fclose(fp); return -1; }
        } else if (strcmp(key, "log_reason") == 0) {
            if (!parse_bool(val, &cfg->log_reason)) { fclose(fp); return -1; }
        } else if (strcmp(key, "timeout_ms") == 0) {
            uint32_t tmp = 0;
            if (!parse_u32(val, &tmp) || tmp < FL_MIN_TIMEOUT_MS || tmp > FL_MAX_TIMEOUT_MS) {
                fclose(fp);
                return -1;
            }
            cfg->timeout_ms = tmp;
        } else if (strcmp(key, "min_uid") == 0) {
            uint32_t tmp = 0;
            if (!parse_u32(val, &tmp) || tmp == 0) { fclose(fp); return -1; }
            cfg->min_uid = tmp;
        } else if (strcmp(key, "rate_limit_max") == 0) {
            uint32_t tmp = 0;
            if (!parse_u32(val, &tmp) || tmp == 0 || tmp > 100U) { fclose(fp); return -1; }
            cfg->rate_limit_max = tmp;
        } else if (strcmp(key, "rate_limit_window_s") == 0) {
            uint32_t tmp = 0;
            if (!parse_u32(val, &tmp) || tmp == 0 || tmp > 3600U) { fclose(fp); return -1; }
            cfg->rate_limit_window_s = tmp;
        } else if (strcmp(key, "socket_path") == 0) {
            if (copy_str_checked(cfg->socket_path, sizeof(cfg->socket_path), val) != 0) { fclose(fp); return -1; }
        } else if (strcmp(key, "template_dir") == 0) {
            if (copy_str_checked(cfg->template_dir, sizeof(cfg->template_dir), val) != 0) { fclose(fp); return -1; }
        } else if (strcmp(key, "model_dir") == 0) {
            if (copy_str_checked(cfg->model_dir, sizeof(cfg->model_dir), val) != 0) { fclose(fp); return -1; }
        } else if (strcmp(key, "manifest_path") == 0) {
            if (copy_str_checked(cfg->manifest_path, sizeof(cfg->manifest_path), val) != 0) { fclose(fp); return -1; }
        } else if (strcmp(key, "camera_device") == 0) {
            if (copy_str_checked(cfg->camera_device, sizeof(cfg->camera_device), val) != 0) { fclose(fp); return -1; }
        } else if (strcmp(key, "verifier_exec") == 0) {
            if (copy_str_checked(cfg->verifier_exec, sizeof(cfg->verifier_exec), val) != 0) { fclose(fp); return -1; }
        }
    }
    fclose(fp);
    return 0;
}

/* --- Minimal SHA-256 implementation (FIPS 180-4) --- */
struct sha256_ctx {
    uint32_t state[8];
    uint64_t bitlen;
    uint8_t data[64];
    size_t datalen;
};

static inline uint32_t rotr32(uint32_t x, uint32_t n)
{
    return (x >> n) | (x << (32U - n));
}

static void sha256_transform(struct sha256_ctx *ctx, const uint8_t data[64])
{
    static const uint32_t k[64] = {
        0x428a2f98U, 0x71374491U, 0xb5c0fbcfU, 0xe9b5dba5U, 0x3956c25bU, 0x59f111f1U, 0x923f82a4U, 0xab1c5ed5U,
        0xd807aa98U, 0x12835b01U, 0x243185beU, 0x550c7dc3U, 0x72be5d74U, 0x80deb1feU, 0x9bdc06a7U, 0xc19bf174U,
        0xe49b69c1U, 0xefbe4786U, 0x0fc19dc6U, 0x240ca1ccU, 0x2de92c6fU, 0x4a7484aaU, 0x5cb0a9dcU, 0x76f988daU,
        0x983e5152U, 0xa831c66dU, 0xb00327c8U, 0xbf597fc7U, 0xc6e00bf3U, 0xd5a79147U, 0x06ca6351U, 0x14292967U,
        0x27b70a85U, 0x2e1b2138U, 0x4d2c6dfcU, 0x53380d13U, 0x650a7354U, 0x766a0abbU, 0x81c2c92eU, 0x92722c85U,
        0xa2bfe8a1U, 0xa81a664bU, 0xc24b8b70U, 0xc76c51a3U, 0xd192e819U, 0xd6990624U, 0xf40e3585U, 0x106aa070U,
        0x19a4c116U, 0x1e376c08U, 0x2748774cU, 0x34b0bcb5U, 0x391c0cb3U, 0x4ed8aa4aU, 0x5b9cca4fU, 0x682e6ff3U,
        0x748f82eeU, 0x78a5636fU, 0x84c87814U, 0x8cc70208U, 0x90befffaU, 0xa4506cebU, 0xbef9a3f7U, 0xc67178f2U
    };
    uint32_t m[64];
    for (int i = 0, j = 0; i < 16; ++i, j += 4) {
        m[i] = ((uint32_t)data[j] << 24) | ((uint32_t)data[j + 1] << 16) |
               ((uint32_t)data[j + 2] << 8) | (uint32_t)data[j + 3];
    }
    for (int i = 16; i < 64; ++i) {
        uint32_t s0 = rotr32(m[i - 15], 7) ^ rotr32(m[i - 15], 18) ^ (m[i - 15] >> 3);
        uint32_t s1 = rotr32(m[i - 2], 17) ^ rotr32(m[i - 2], 19) ^ (m[i - 2] >> 10);
        m[i] = m[i - 16] + s0 + m[i - 7] + s1;
    }
    uint32_t a = ctx->state[0], b = ctx->state[1], c = ctx->state[2], d = ctx->state[3];
    uint32_t e = ctx->state[4], f = ctx->state[5], g = ctx->state[6], h = ctx->state[7];
    for (int i = 0; i < 64; ++i) {
        uint32_t s1 = rotr32(e, 6) ^ rotr32(e, 11) ^ rotr32(e, 25);
        uint32_t ch = (e & f) ^ ((~e) & g);
        uint32_t t1 = h + s1 + ch + k[i] + m[i];
        uint32_t s0 = rotr32(a, 2) ^ rotr32(a, 13) ^ rotr32(a, 22);
        uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
        uint32_t t2 = s0 + maj;
        h = g; g = f; f = e; e = d + t1;
        d = c; c = b; b = a; a = t1 + t2;
    }
    ctx->state[0] += a; ctx->state[1] += b; ctx->state[2] += c; ctx->state[3] += d;
    ctx->state[4] += e; ctx->state[5] += f; ctx->state[6] += g; ctx->state[7] += h;
}

static void sha256_init(struct sha256_ctx *ctx)
{
    ctx->datalen = 0;
    ctx->bitlen = 0;
    ctx->state[0] = 0x6a09e667U; ctx->state[1] = 0xbb67ae85U;
    ctx->state[2] = 0x3c6ef372U; ctx->state[3] = 0xa54ff53aU;
    ctx->state[4] = 0x510e527fU; ctx->state[5] = 0x9b05688cU;
    ctx->state[6] = 0x1f83d9abU; ctx->state[7] = 0x5be0cd19U;
}

static void sha256_update(struct sha256_ctx *ctx, const uint8_t *data, size_t len)
{
    for (size_t i = 0; i < len; ++i) {
        ctx->data[ctx->datalen++] = data[i];
        if (ctx->datalen == 64) {
            sha256_transform(ctx, ctx->data);
            ctx->bitlen += 512;
            ctx->datalen = 0;
        }
    }
}

static void sha256_final(struct sha256_ctx *ctx, uint8_t hash[32])
{
    size_t i = ctx->datalen;
    if (ctx->datalen < 56) {
        ctx->data[i++] = 0x80;
        while (i < 56)
            ctx->data[i++] = 0x00;
    } else {
        ctx->data[i++] = 0x80;
        while (i < 64)
            ctx->data[i++] = 0x00;
        sha256_transform(ctx, ctx->data);
        memset(ctx->data, 0, 56);
    }
    ctx->bitlen += (uint64_t)ctx->datalen * 8ULL;
    for (int j = 0; j < 8; ++j)
        ctx->data[63 - j] = (uint8_t)((ctx->bitlen >> (j * 8)) & 0xFFU);
    sha256_transform(ctx, ctx->data);
    for (int j = 0; j < 8; ++j) {
        hash[j * 4 + 0] = (uint8_t)((ctx->state[j] >> 24) & 0xFFU);
        hash[j * 4 + 1] = (uint8_t)((ctx->state[j] >> 16) & 0xFFU);
        hash[j * 4 + 2] = (uint8_t)((ctx->state[j] >> 8) & 0xFFU);
        hash[j * 4 + 3] = (uint8_t)(ctx->state[j] & 0xFFU);
    }
}

int fl_sha256_file_hex(const char *path, char out_hex[65])
{
    int fd = open(path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0)
        return -1;
    struct sha256_ctx ctx;
    sha256_init(&ctx);
    uint8_t buf[8192];
    for (;;) {
        ssize_t n = read(fd, buf, sizeof(buf));
        if (n < 0) {
            if (errno == EINTR)
                continue;
            close(fd);
            return -1;
        }
        if (n == 0)
            break;
        sha256_update(&ctx, buf, (size_t)n);
    }
    close(fd);
    uint8_t digest[32];
    sha256_final(&ctx, digest);
    static const char hex[] = "0123456789abcdef";
    for (int i = 0; i < 32; ++i) {
        out_hex[i * 2] = hex[(digest[i] >> 4) & 0x0FU];
        out_hex[i * 2 + 1] = hex[digest[i] & 0x0FU];
    }
    out_hex[64] = '\0';
    return 0;
}

int fl_verify_manifest_entry(const char *manifest_path, const char *file_path, const char *expected_name)
{
    char actual[65];
    if (fl_sha256_file_hex(file_path, actual) != 0)
        return -1;
    FILE *fp = fopen(manifest_path, "r");
    if (!fp)
        return -1;
    char line[512];
    int matched = 0;
    while (fgets(line, sizeof(line), fp) != NULL) {
        char *s = trim_ws(line);
        if (*s == '\0' || *s == '#')
            continue;
        if (strlen(s) < 67)
            continue;
        char expected_hex[65];
        memcpy(expected_hex, s, 64);
        expected_hex[64] = '\0';
        for (int i = 0; i < 64; ++i)
            expected_hex[i] = (char)tolower((unsigned char)expected_hex[i]);
        char *name = trim_ws(s + 64);
        if (*name == '*')
            name++;
        const char *base = strrchr(name, '/');
        base = base ? base + 1 : name;
        if (strcmp(base, expected_name) == 0) {
            volatile uint8_t diff = 0;
            for (int i = 0; i < 64; ++i)
                diff |= (uint8_t)(actual[i] ^ expected_hex[i]);
            matched = (diff == 0) ? 1 : -1;
            break;
        }
    }
    fclose(fp);
    return matched == 1 ? 0 : -1;
}

const char *fl_reason_name(uint32_t reason)
{
    switch (reason) {
    case FL_REASON_OK: return "ok";
    case FL_REASON_DISABLED: return "disabled";
    case FL_REASON_BAD_REQUEST: return "bad_request";
    case FL_REASON_UNAUTHORIZED_PEER: return "unauthorized_peer";
    case FL_REASON_REPLAY: return "replay";
    case FL_REASON_RATE_LIMITED: return "rate_limited";
    case FL_REASON_UID_INVALID: return "uid_invalid";
    case FL_REASON_TEMPLATE_INVALID: return "template_invalid";
    case FL_REASON_MODEL_INVALID: return "model_invalid";
    case FL_REASON_CAMERA_INVALID: return "camera_invalid";
    case FL_REASON_CAMERA_BUSY: return "camera_busy";
    case FL_REASON_NO_MATCH: return "no_match";
    case FL_REASON_PAD_FAILED: return "pad_failed";
    case FL_REASON_PAD_UNAVAILABLE: return "pad_unavailable";
    case FL_REASON_TIMEOUT: return "timeout";
    default: return "internal";
    }
}
