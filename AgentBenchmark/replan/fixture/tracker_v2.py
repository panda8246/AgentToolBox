"""V2 允许不同任务并行，新增只含已完成记录的导出。"""
import json


def start(log, name, minute):
    if any(name == key and end is None for key, _, end in log):
        return False
    log.append([name, minute, None])
    return True


def history(log):
    return sum(end - start for _, start, end in log if end is not None)


def dump(log):
    return json.dumps(log, ensure_ascii=False)


def export(log):
    return dump([row for row in log if row[2] is not None])
