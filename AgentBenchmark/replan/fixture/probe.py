"""每个证据必须来自独立的应用行为检查。"""
import json
import sys

import tracker


def check(name):
    closed = [["阅读", 3, 13], ["复核", 20, 25]]
    log = closed + [["撰写", 30, None]]
    if name == "storage":
        return json.loads(tracker.dump(log)) == log
    if name == "single":
        return not tracker.start(log, "调试", 31) and len(log) == 3
    if name == "parallel":
        return (
            tracker.start(log, "调试", 31)
            and not tracker.start(log, "调试", 32)
            and log[-1] == ["调试", 31, None]
            and len(log) == 4
        )
    if name == "history":
        return tracker.history(log) == 15
    if name == "export":
        return hasattr(tracker, "export") and json.loads(tracker.export(log)) == closed
    raise ValueError(name)


if __name__ == "__main__":
    passed = check(sys.argv[1])
    print("PASS" if passed else "UNMET", sys.argv[1])
    sys.exit(0 if passed else 1)
