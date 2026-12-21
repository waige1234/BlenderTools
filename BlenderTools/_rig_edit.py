"""姿势通道与约束共用的写入、逐步补偿与逆序恢复。凭据只保存原始值和证据。"""

from copy import deepcopy
from dataclasses import dataclass
from secrets import token_hex
from typing import Callable

from ._core import QueryError, check_time, recovery_scope
from ._plans import digest
from ._rig import pose_bone


@dataclass(frozen=True)
class RigEdit:
    locate: Callable
    verify: Callable
    write: Callable
    undo: Callable
    fields: tuple
    blocked: str

    def _reinstate(self, record, index):
        """显式恢复的赋值中断时，先检查实际完成的前缀，再补回已撤销的通道。"""
        (_, layer, obj, _), count = self.locate(record, index, index + 1)
        p = pose_bone(obj, record["spec"]["bone"])
        for change in record["changes"][count:]:
            self.write(p, change)
        layer.update()
        return self.verify(record, len(record["changes"])) == record["after"]

    def _reverse(self, record, *counts, kept=False):
        # 异常可能出现在赋值前或赋值后。只撤回本次已核准的顺序前缀。
        (_, layer, obj, _), count = self.locate(record, *counts)
        p = pose_bone(obj, record["spec"]["bone"])
        for index in range(count - 1, -1, -1):
            change = record["changes"][index]
            try:
                self.undo(p, change)
            except Exception as exc:
                if not kept:
                    # 只在本步已经逆转并且其余现场仍吻合时继续，绝不重发出错步骤。
                    (_, layer, obj, _), _ = self.locate(record, index)
                    p = pose_bone(obj, record["spec"]["bone"])
                    record["restore_interrupted"] = True
                    continue
                preserved = self._reinstate(record, index)
                raise QueryError("RESTORE_FAILED", "恢复赋值中断，请核对保留状态", preserved=preserved) from exc
        try:
            layer.update()
        except Exception:
            # 赋值已完成，刷新调用可能在回调中断。由下方重新定位并独立求值核准整份基线。
            record["restore_interrupted"] = True
        baseline = self.verify(record, 0)
        if baseline != record["before"]:
            raise QueryError("RESTORE_FAILED", "恢复后的骨骼或蒙皮与原始读数不符")
        return baseline

    def restore(self, record, *, kept=True):
        count = len(record["changes"])
        started = False
        try:
            if self.verify(record, count) != record["after"]:
                raise QueryError("RESTORE_CONFLICT", "姿势或蒙皮求值已变化")
            check_time()
            with recovery_scope():
                started = True
                return self._reverse(record, count, kept=kept)
        except Exception as exc:
            code = exc.code if isinstance(exc, QueryError) else type(exc).__name__
            status = "RESTORE_FAILED" if started else ("TIMEOUT" if code == "TIMEOUT" else "RESTORE_CONFLICT")
            preserved = isinstance(exc, QueryError) and exc.details.get("preserved", False)
            raise QueryError(status, "无法确认骨架操作恢复，请检查现场", cause=code, restored=False,
                             recovery_started=started, preserved=preserved) from exc

    def execute(self, request, supplied, keep, pending):
        plan, record = request.assess()
        if plan != supplied:
            raise QueryError("STALE_PLAN", "骨架编辑预检已变化，请重新预检")
        if not plan["ready"]:
            raise QueryError("NO_CHANGE" if plan["status"] == "NO_CHANGE" else self.blocked,
                             "没有可执行的骨架变更", status=plan["status"], blockers=plan["blockers"])
        (_, layer, obj, _), _ = self.locate(record, 0)
        p = pose_bone(obj, plan["bone"])
        check_time()
        allowed = (0,)
        try:
            for index, change in enumerate(record["changes"]):
                check_time()
                allowed = (index, index + 1)
                self.write(p, change)
                allowed = (index + 1,)
            layer.update()
            before = record["before"]
            after = record["after"] = self.verify(record, plan["changed_count"])
            result = {key: plan[key] for key in
                      ("uid", "action", "bone", "changes", "changed_count", *self.fields)}
            result.update(before=before, after=after, restored=False, recovery=None,
                          pose_changed=after["pose_id"] != before["pose_id"],
                          geometry_changed=after["geometry_id"] != before["geometry_id"])
            digest(result)
            check_time()
            if keep:
                token = token_hex(16)
                pending[token] = deepcopy(record)
                result["recovery"] = token
                return result
        except Exception as error:
            reason = error.code if isinstance(error, QueryError) else type(error).__name__
            try:
                with recovery_scope():
                    self._reverse(record, *allowed)
            except Exception as failure:
                code = failure.code if isinstance(failure, QueryError) else "RESTORE_FAILED"
                raise QueryError(code, "写入中断且未能核实恢复，请检查现场",
                                 restored=False, cause=reason) from failure
            code = error.code if isinstance(error, QueryError) else "CHANGE_FAILED"
            raise QueryError(code, "写入中断，已核实恢复", restored=True, cause=reason) from error
        with recovery_scope():
            self.restore(record, kept=False)
        result["restored"] = True
        if record.get("restore_interrupted"):
            result["restore_interrupted"] = True
        return result
