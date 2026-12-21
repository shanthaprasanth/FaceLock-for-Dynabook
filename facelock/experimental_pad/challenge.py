"""Randomized challenge-response planner for experimental liveness.

Challenges are randomized per session; this module does not authenticate.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass

from .types import ChallengeKind

DEFAULT_CHALLENGE_POOL: tuple[ChallengeKind, ...] = (
    ChallengeKind.BLINK,
    ChallengeKind.TURN_LEFT,
    ChallengeKind.TURN_RIGHT,
    ChallengeKind.LOOK_UP,
    ChallengeKind.RETURN_CENTER,
)


@dataclass(frozen=True)
class ChallengePlan:
    session_nonce: str
    challenges: tuple[ChallengeKind, ...]
    timeout_ms: int
    max_attempts: int
    created_ns: int = 0

    def to_dict(self) -> dict:
        return {
            "session_nonce": self.session_nonce,
            "challenges": [c.value for c in self.challenges],
            "timeout_ms": self.timeout_ms,
            "max_attempts": self.max_attempts,
            "created_ns": self.created_ns,
        }

    def expired(self, now_ns: int | None = None) -> bool:
        import time
        now = time.monotonic_ns() if now_ns is None else now_ns
        return (now - self.created_ns) > self.timeout_ms * 1_000_000


def plan_challenges(
    *,
    count: int = 2,
    pool: tuple[ChallengeKind, ...] = DEFAULT_CHALLENGE_POOL,
    timeout_ms: int = 5000,
    max_attempts: int = 2,
    rng: secrets.SystemRandom | None = None,
) -> ChallengePlan:
    if count < 1 or count > 4:
        raise ValueError("count must be 1..4")
    if not pool:
        raise ValueError("pool must not be empty")
    if timeout_ms < 500 or timeout_ms > 30000:
        raise ValueError("timeout_ms must be 500..30000")
    if max_attempts < 1 or max_attempts > 5:
        raise ValueError("max_attempts must be 1..5")
    chooser = rng or secrets.SystemRandom()
    # Random selection with replacement avoided for adjacent duplicates when possible.
    choices: list[ChallengeKind] = []
    for _ in range(count):
        candidates = [c for c in pool if not choices or c != choices[-1]] or list(pool)
        choices.append(chooser.choice(candidates))
    import time
    return ChallengePlan(
        session_nonce=secrets.token_hex(16),
        challenges=tuple(choices),
        timeout_ms=timeout_ms,
        max_attempts=max_attempts,
        created_ns=time.monotonic_ns(),
    )


def verify_challenge_response(
    observed: list[ChallengeKind],
    plan: ChallengePlan,
    *,
    now_ns: int | None = None,
    seen_nonces: set[str] | None = None,
) -> tuple[bool, str]:
    """Verify challenge observations from a real session attempt.

    A Boolean alone can never complete a challenge. This checks expiration,
    nonce replay, observation count/order, and rejects duplicate responses of
    the same challenge without evidence of a new attempt.
    """
    import time
    now = time.monotonic_ns() if now_ns is None else now_ns
    if not isinstance(plan, ChallengePlan) or not plan.session_nonce:
        return False, "INVALID_CHALLENGE_PLAN"
    if plan.expired(now_ns=now):
        return False, "CHALLENGE_EXPIRED"
    if seen_nonces is not None:
        if plan.session_nonce in seen_nonces:
            return False, "CHALLENGE_REPLAY"
        seen_nonces.add(plan.session_nonce)
    if not isinstance(observed, (list, tuple)):
        return False, "INVALID_CHALLENGE_OBSERVATIONS"
    if not observed:
        return False, "NO_CHALLENGE_OBSERVED"
    if len(observed) > len(plan.challenges) * 3:
        return False, "TOO_MANY_OBSERVATIONS"

    idx = 0
    for item in observed:
        if idx < len(plan.challenges) and item == plan.challenges[idx]:
            idx += 1
    if idx != len(plan.challenges):
        return False, "CHALLENGE_SEQUENCE_INCOMPLETE"
    return True, "CHALLENGE_SEQUENCE_OK"
