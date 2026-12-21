#ifndef FACELOCK_PROTOCOL_H
#define FACELOCK_PROTOCOL_H

#include <stddef.h>
#include <stdint.h>

#define FL_PROTOCOL_MAGIC 0x464C4B31U /* "FLK1" */
#define FL_PROTOCOL_VERSION 1U
#define FL_NONCE_SIZE 32U
#define FL_SERVICE_NAME_SIZE 16U
#define FL_MAX_MESSAGE_SIZE 128U
#define FL_DEFAULT_TIMEOUT_MS 2500U
#define FL_MIN_TIMEOUT_MS 100U
#define FL_MAX_TIMEOUT_MS 10000U
#define FL_DEFAULT_MIN_UID 1000U

#define FL_DEFAULT_SOCKET_PATH "/run/facelock/auth.sock"
#define FL_DEFAULT_CONFIG_PATH "/etc/facelock/auth.conf"
#define FL_DEFAULT_TEMPLATE_DIR "/var/lib/facelock/templates"
#define FL_DEFAULT_MODEL_DIR "/usr/share/facelock/models"
#define FL_DEFAULT_MANIFEST_PATH "/etc/facelock/models.sha256"
#define FL_DEFAULT_CAMERA_PATH "/dev/v4l/by-path/pci-0000:00:14.0-usb-0:6:1.2-video-index0"
#define FL_DEFAULT_VERIFIER_PATH "/usr/lib/facelock/facelock-verify"

enum fl_message_type {
    FL_MSG_AUTH_REQUEST = 1,
    FL_MSG_AUTH_RESPONSE = 2
};

/* Deny-only release: no response may represent a successful face unlock. */
enum fl_auth_result {
    FL_RESULT_DENY = 0
};

enum fl_pad_status {
    FL_PAD_NONE = 0,
    FL_PAD_FAIL = 1,
    FL_PAD_UNAVAILABLE = 2,
    FL_PAD_PASS = 3
};

enum fl_reason_code {
    FL_REASON_OK = 0,
    FL_REASON_DISABLED = 1,
    FL_REASON_BAD_REQUEST = 2,
    FL_REASON_UNAUTHORIZED_PEER = 3,
    FL_REASON_REPLAY = 4,
    FL_REASON_RATE_LIMITED = 5,
    FL_REASON_UID_INVALID = 6,
    FL_REASON_TEMPLATE_INVALID = 7,
    FL_REASON_MODEL_INVALID = 8,
    FL_REASON_CAMERA_INVALID = 9,
    FL_REASON_CAMERA_BUSY = 10,
    FL_REASON_NO_MATCH = 11,
    FL_REASON_PAD_FAILED = 12,
    FL_REASON_PAD_UNAVAILABLE = 13,
    FL_REASON_TIMEOUT = 14,
    FL_REASON_INTERNAL = 15
};

struct fl_auth_request {
    uint32_t magic;
    uint32_t version;
    uint32_t message_type;
    uint32_t uid;
    uint32_t flags;
    uint32_t timeout_ms;
    uint64_t request_ts_ns;
    uint8_t nonce[FL_NONCE_SIZE];
    char service[FL_SERVICE_NAME_SIZE];
};

struct fl_auth_response {
    uint32_t magic;
    uint32_t version;
    uint32_t message_type;
    uint32_t result;
    uint32_t reason;
    uint32_t pad_status;
    uint64_t response_ts_ns;
    uint8_t nonce[FL_NONCE_SIZE];
};

struct fl_auth_config {
    int enabled;
    int require_pad;
    int log_reason;
    uint32_t timeout_ms;
    uint32_t min_uid;
    uint32_t rate_limit_max;
    uint32_t rate_limit_window_s;
    char socket_path[256];
    char template_dir[256];
    char model_dir[256];
    char manifest_path[256];
    char camera_device[256];
    char verifier_exec[256];
};

int fl_validate_request(const struct fl_auth_request *request, uint32_t expected_uid);
int fl_validate_request_bounds(const struct fl_auth_request *request, uint32_t min_uid);
int fl_validate_response(const struct fl_auth_response *response, const struct fl_auth_request *request);

uint64_t fl_monotonic_ns(void);
int fl_random_bytes(uint8_t *buf, size_t len);
int fl_send_exact(int fd, const void *buf, size_t len, int timeout_ms);
int fl_recv_exact(int fd, void *buf, size_t len, int timeout_ms);
int fl_peer_is_authorized(uint32_t peer_uid, uint32_t peer_gid, uint32_t expected_uid, int require_root_gid);

void fl_config_defaults(struct fl_auth_config *cfg);
int fl_load_config(const char *path, struct fl_auth_config *cfg, int require_root_owner);
int fl_check_secure_file(const char *path, int require_root_owner, int allow_group_read);
int fl_sha256_file_hex(const char *path, char out_hex[65]);
int fl_verify_manifest_entry(const char *manifest_path, const char *file_path, const char *expected_name);
const char *fl_reason_name(uint32_t reason);

#endif
