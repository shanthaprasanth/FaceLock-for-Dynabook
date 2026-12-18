#include <assert.h>
#include <string.h>
#include "facelock_protocol.h"

int main(void)
{
    struct fl_auth_request req = {0};
    struct fl_auth_response res = {0};
    req.version = FL_PROTOCOL_VERSION;
    req.message_type = FL_MSG_AUTH_REQUEST;
    req.uid = 1000;
    memset(req.nonce, 0x5a, FL_NONCE_SIZE);
    assert(fl_validate_request(&req, 1000));
    assert(!fl_validate_request(&req, 1001));
    res.version = FL_PROTOCOL_VERSION;
    res.message_type = FL_MSG_AUTH_RESPONSE;
    res.result = FL_RESULT_DENY;
    memcpy(res.nonce, req.nonce, FL_NONCE_SIZE);
    assert(fl_validate_response(&res, &req));
    res.nonce[0] ^= 1;
    assert(!fl_validate_response(&res, &req));
    res.nonce[0] ^= 1;
    res.result = 99;
    assert(!fl_validate_response(&res, &req));
    return 0;
}
