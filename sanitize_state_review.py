"""Create a redacted review-only copy of the legacy JSON trade state.

The source file is never modified. Telegram chat/channel identifiers and
message IDs in all active-trade message references are redacted.
The output is for schema/semantic review only and must never be used for
production migration or startup.
"""
from __future__ import annotations

import argparse
import json
import os
import stat
from pathlib import Path

from legacy_state_importer import inspect_state_file


def create_sanitized_review_copy(source_path: str, output_path: str) -> dict:
    source = Path(source_path)
    output = Path(output_path)
    try:
        info = source.lstat()
    except OSError as exc:
        raise ValueError("Source state file is unavailable") from exc
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise ValueError("Source state must be a regular non-symlink file")
    if source.resolve() == output.resolve():
        raise ValueError("Output must not replace the source state file")
    if output.exists() or output.is_symlink():
        raise FileExistsError("Sanitized output already exists")
    if output.parent.is_symlink() or not output.parent.is_dir():
        raise ValueError("Output directory must be an existing non-symlink directory")

    validated = inspect_state_file(source)
    sanitized = {
        "active_trade": validated["active_trade"],
        "last_signal_candle": validated["last_signal_candle"],
        "public_signals_sent": validated["public_signals_sent"],
        "public_signals_date": validated["public_signals_date"],
    }
    trade = sanitized["active_trade"]
    redacted_count = 0
    if trade is not None:
        original_ids = trade.get("message_ids", {})
        redacted_count = len(original_ids)
        trade["message_ids"] = {
            f"channel_{index}": index
            for index, _ in enumerate(sorted(original_ids), start=1)
        }
        forward_events = trade.get("public_forward_events", {})
        redacted_events = {}
        for event_index, (event_key, event) in enumerate(sorted(forward_events.items()), start=1):
            safe_event = {"status": event["status"]}
            if "vip_result_message_id" in event:
                safe_event["vip_result_message_id"] = event_index
            if "public_forward_message_id" in event:
                safe_event["public_forward_message_id"] = event_index
            redacted_events[event_key] = safe_event
            redacted_count += sum(
                key in event for key in ("vip_result_message_id", "public_forward_message_id")
            )
        if "public_forward_events" in trade:
            trade["public_forward_events"] = redacted_events

    payload = json.dumps(sanitized, ensure_ascii=False, indent=2, allow_nan=False)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    fd = os.open(str(output), flags, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        parent_fd = os.open(str(output.parent), os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(parent_fd)
        finally:
            os.close(parent_fd)
    except Exception:
        try:
            output.unlink()
        except OSError:
            pass
        raise

    return {
        "output_path": str(output),
        "active_trade_present": trade is not None,
        "redacted_message_id_entries": redacted_count,
        "source_modified": False,
        "review_only": True,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Create a redacted review-only GOLD AI state copy")
    parser.add_argument("source", help="Source gold_ai_state.json; never modified")
    parser.add_argument("--output", required=True, help="New output path; must not already exist")
    args = parser.parse_args()
    result = create_sanitized_review_copy(args.source, args.output)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
