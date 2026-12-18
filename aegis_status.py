import json
import os
import time
from pathlib import Path

# Prefer IR status (current service). Fall back to legacy status.json.
IR_STATUS = Path.home() / ".local/share/aegis-face/status-ir.json"
LEGACY_STATUS = Path.home() / ".local/share/aegis-face/status.json"


def load_status():
    for path in (IR_STATUS, LEGACY_STATUS):
        try:
            data = json.loads(path.read_text())
            data["_path"] = str(path)
            return data
        except Exception:
            continue
    return None


def fmt(value, digits=3):
    if value is None:
        return "-"
    try:
        return f"{float(value):.{digits}f}"
    except Exception:
        return str(value)


def main():
    last_print = 0.0
    while True:
        d = load_status()
        now = time.time()
        if not d:
            line = "FACE: STATUS UNAVAILABLE"
        else:
            age = now - float(d.get("time", 0) or 0)
            status = str(d.get("status", "UNKNOWN"))
            score = d.get("score")
            ema = d.get("ema_score")
            faces = d.get("faces")
            matches = d.get("matches_in_window")
            frame_mean = d.get("frame_mean")
            note = d.get("note")

            stale = age > 2.5
            if stale:
                line = f"FACE: SCANNER OFFLINE (last={status}, age={age:.1f}s)"
            else:
                line = (
                    f"FACE: {status}"
                    f" | score={fmt(score)}"
                    f" | ema={fmt(ema)}"
                    f" | faces={faces if faces is not None else '-'}"
                    f" | matches={matches if matches is not None else '-'}"
                    f" | mean={fmt(frame_mean, 1)}"
                )
                if note:
                    line += f" | {note}"

            # Show source only occasionally to keep output readable.
            if int(now) % 10 == 0 and now - last_print > 0.9:
                line += f"  [{os.path.basename(d.get('_path', 'status'))}]"

        print(line, flush=True)
        last_print = now
        time.sleep(0.5)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
