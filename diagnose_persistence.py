"""Read-only FadeHost persistence diagnostic. Never changes or deletes files."""
import json
import stat
from pathlib import Path

from legacy_state_importer import inspect_state_file

STATE = Path("/data/gold_ai_state.json")
MARKER = Path(str(STATE) + ".persistence_failed")


def describe_file(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return "MISSING"
    except OSError as exc:
        return f"INSPECTION_ERROR:{type(exc).__name__}"
    if stat.S_ISLNK(info.st_mode):
        return "UNSAFE_SYMLINK"
    if not stat.S_ISREG(info.st_mode):
        return "UNSAFE_NOT_REGULAR_FILE"
    return "PRESENT"


def main():
    print("=== GOLD AI ELITE READ-ONLY PERSISTENCE DIAGNOSTIC ===", flush=True)
    print(f"STATE_FILE={describe_file(STATE)}", flush=True)
    print(f"FAILURE_MARKER={describe_file(MARKER)}", flush=True)

    if describe_file(STATE) == "PRESENT":
        try:
            preview = inspect_state_file(STATE)
            print("STATE_VALIDATION=OK", flush=True)
            print(f"ACTIVE_TRADE_PRESENT={preview['active_trade'] is not None}", flush=True)
            print(f"PUBLIC_SIGNALS_SENT={preview['public_signals_sent']}", flush=True)
            print(f"PUBLIC_SIGNALS_DATE={preview['public_signals_date']}", flush=True)
            print(f"STATE_SHA256={preview['source_sha256']}", flush=True)
        except Exception as exc:
            print(f"STATE_VALIDATION=FAILED:{type(exc).__name__}", flush=True)

    if describe_file(MARKER) == "PRESENT":
        try:
            marker = json.loads(MARKER.read_text(encoding="utf-8"))
            valid = (
                isinstance(marker, dict)
                and marker.get("status") == "PERSISTENCE_FAILURE"
                and marker.get("reason") == "Trading halted; owner reconciliation is required"
            )
            print(f"MARKER_CONTENT_VALID={valid}", flush=True)
        except Exception as exc:
            print(f"MARKER_CONTENT_VALID=NO:{type(exc).__name__}", flush=True)

    print("READ_ONLY=True", flush=True)
    print("NO_FILES_CHANGED=True", flush=True)


if __name__ == "__main__":
    main()
