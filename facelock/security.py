"""Fail-closed authentication policy helpers.

FaceLock currently provides *visual status only*. The functions here exist so
that tests can assert the security boundary: user-writable status files are
never accepted as identity evidence, and face authentication is denied until a
real privileged component exists.
"""

FACE_AUTH_ENABLED = False  # Never auto-enable. Explicit opt-in + security review required.


def status_is_authentication_evidence(status_data):
    """Always false: a user-writable status file is display data only."""
    return False


def face_auth_decision(status_data=None, attestation=None):
    """Return a PAM-style result. Always fails closed in this release.

    ``attestation`` is reserved for a future root-owned authenticator verified
    over SO_PEERCRED with nonce/anti-replay checks. No such component exists,
    so every request is denied regardless of status file contents.
    """
    if not FACE_AUTH_ENABLED or attestation is None:
        return "DENY"
    return "DENY"


def fallback_available(fingerprint=True, password=True):
    """Document/test helper: fingerprint and password remain available."""
    return bool(fingerprint or password)
