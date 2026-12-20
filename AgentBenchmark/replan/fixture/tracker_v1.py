"""V1 的半成品，已支持单任务和历史记录，尚未实现 CSV。"""
import json


def start(log, name, minute):
    if any(end is None for _, _, end in log):
        return False
    log.append([name, minute, None])
    return True


def history(log):
    return sum(end - start for _, start, end in log if end is not None)


def dump(log):
    return json.dumps(log, ensure_ascii=False)
