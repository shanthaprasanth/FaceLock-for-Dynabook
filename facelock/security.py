"""Deny-only authentication policy for the visual status release.

FaceLock provides *visual status only*. These helpers exist so tests and
reviewers can assert the boundary: a user-writable status file is never identity
evidence, and no caller-supplied attestation or PAD result can authorize PAM.

``FACE_AUTH_ENABLED`` is a documented diagnostic constant. It is never
consulted as an allow switch; this release has no privileged authentication
channel, so every decision is DENY regardless of its value.
"""

FACE_AUTH_ENABLED = False  # Never auto-enable. Explicit opt-in + review required.


def status_is_authentication_evidence(status_data):
    """Always false: a user-writable status file is display data only."""
    return False


def face_auth_decision(status_data=None, attestation=None, pad_result=None):
    """Always return ``DENY`` in this release.

    The arguments are accepted for API compatibility with the design document
    and security tests. They are deliberately ignored: no status file,
    attestation object, algorithm score, or experimental PAD result may produce
    an allow decision in this release.
    """
    del status_data, attestation, pad_result
    return "DENY"


def fallback_available(fingerprint=True, password=True):
    """Document/test helper: fingerprint and password remain available."""
    return bool(fingerprint or password)
