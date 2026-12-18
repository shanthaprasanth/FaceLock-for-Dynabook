#include "facelock_protocol.h"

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

int fl_validate_request(const struct fl_auth_request *request, uint32_t expected_uid)
{
    if (!request || expected_uid == 0)
        return 0;
    if (request->version != FL_PROTOCOL_VERSION)
        return 0;
    if (request->message_type != FL_MSG_AUTH_REQUEST)
        return 0;
    if (request->uid != expected_uid || request->reserved != 0)
        return 0;
    return nonce_valid(request->nonce);
}

int fl_validate_response(const struct fl_auth_response *response, const struct fl_auth_request *request)
{
    if (!response || !request)
        return 0;
    if (response->version != FL_PROTOCOL_VERSION)
        return 0;
    if (response->message_type != FL_MSG_AUTH_RESPONSE)
        return 0;
    if (response->reserved != 0)
        return 0;
    if (response->result != FL_RESULT_ALLOW && response->result != FL_RESULT_DENY)
        return 0;
    if (!nonce_valid(response->nonce) || !nonce_valid(request->nonce))
        return 0;
    return nonce_equal(response->nonce, request->nonce);
}
