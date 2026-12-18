#ifndef FACELOCK_PROTOCOL_H
#define FACELOCK_PROTOCOL_H

#include <stdint.h>

#define FL_PROTOCOL_VERSION 1U
#define FL_NONCE_SIZE 32U
#define FL_MAX_MESSAGE_SIZE 128U

enum fl_message_type {
    FL_MSG_AUTH_REQUEST = 1,
    FL_MSG_AUTH_RESPONSE = 2
};

enum fl_auth_result {
    FL_RESULT_DENY = 0,
    FL_RESULT_ALLOW = 1
};

struct fl_auth_request {
    uint32_t version;
    uint32_t message_type;
    uint32_t uid;
    uint32_t reserved;
    uint8_t nonce[FL_NONCE_SIZE];
};

struct fl_auth_response {
    uint32_t version;
    uint32_t message_type;
    uint32_t result;
    uint32_t reserved;
    uint8_t nonce[FL_NONCE_SIZE];
};

int fl_validate_request(const struct fl_auth_request *request, uint32_t expected_uid);
int fl_validate_response(const struct fl_auth_response *response, const struct fl_auth_request *request);

#endif
