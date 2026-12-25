import csv
import io
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch
import zipfile

root = Path(__file__).resolve().parents[1] / "skills/mia-eval/scripts"
module = runpy.run_path(str(root/"from_link.py"))
convert = module["from_link"]
link = "https://mia-ai.bytedance.net/evaluation/remark?space_id=1&task_id=42"


def command(cli, *args):
    if args[0] == "version":
        return {}
    if args[0] == "doctor":
        return {"context": {"space_id": 1}}
    if args[2] == "get":
        return {"tasks": {"42": dict(eval_type=4, version=1, motif_id="7",
                                      dataset_info={"dataset_id":"2"}, agent_eval_config={"agent_id":"3"})}}
    if args[2] == "export":
        return {}
    return {"total": 1, "records": [dict(status=4, task_id="42", session_id="6", data_id="8",
            data_item=dict(item_id="8", data='[{"user_input":"问题"}]'),
            exec_cycles=[dict(exec_cycle=1, status=3)])]}


def archive(complete):
    raw = io.BytesIO()
    text = io.StringIO()
    writer = csv.writer(text)
    writer.writerow(["任务ID","MotifID","会话ID","轮次","输出","工具调用结果"])
    writer.writerow(["42","7","6",1,"回复" if complete else "",
                     json.dumps([dict(name="lookup", tool_call_id="1", request="{}",output="{}")]) if complete else ""])
    with zipfile.ZipFile(raw, "w") as z:
        z.writestr("评测明细.csv", text.getvalue())
    return raw


class LinkTests(unittest.TestCase):
    def test_online_and_missing_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)/"data.csv"
            with patch.dict(convert.__globals__, command=command, download=lambda *_:archive(False)):
                with self.assertRaises(ValueError):
                    convert(link, target, "cli")
                self.assertFalse(target.exists())
                (Path(tmp)/"MIA评估数据导出_42_1.zip").write_bytes(archive(True).getvalue())
                self.assertIn("本地", convert(link, target, "cli", downloads=Path(tmp))["source"])
            with patch.dict(convert.__globals__, command=command, download=lambda *_:archive(True)):
                result = convert(link, Path(tmp)/"online.csv", "cli")
                self.assertEqual(result["calls"], 1)
                self.assertIn("自动导出", result["source"])

    def test_reject_other_task(self):
        with self.assertRaises(ValueError):
            module["download"]({"status_info":{"status_msg":
                "https://tosv.byted.org/obj/pony-mia-tos/export/evaluation_score/MIA评估数据导出_41_1.zip"}}, "42")
