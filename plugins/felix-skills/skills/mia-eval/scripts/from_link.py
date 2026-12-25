"""从单个 MIA Alfred 评测链接生成评分 Workflow 的 UTF-8 CSV。"""
import argparse
import csv
import io
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile
import time
from urllib.parse import parse_qs, quote, unquote, urlsplit
from urllib.request import HTTPRedirectHandler, build_opener
import zipfile

workflow = runpy.run_path(str(Path(__file__).with_name("workflow_eval.py")))
require = workflow["require"]
MAX_BYTES = 512 * 1024 * 1024


def parse_link(link):
    url = urlsplit(link.replace(r"\&", "&"))
    require(url.scheme == "https" and url.netloc == "mia-ai.bytedance.net"
            and url.path.rstrip("/") == "/evaluation/remark", "请提供 MIA 评测任务链接")
    query = parse_qs(url.query)
    for key in ("space_id", "task_id"):
        require(len(query.get(key, [])) == 1 and re.fullmatch("[1-9][0-9]*", query[key][0]),
                f"缺少唯一有效的 {key}")
    return query["space_id"][0], query["task_id"][0]


def command(cli, *args):
    for attempt in range(3):
        try:
            result = subprocess.run([cli, "--no-version-check", "--output", "json", *args],
                                    capture_output=True, timeout=120, check=True)
            response = json.loads(result.stdout)
        except (subprocess.SubprocessError, json.JSONDecodeError) as exc:
            if attempt == 2:
                raise ValueError(f"官方 CLI 执行失败：{' '.join(args[:3])}") from exc
        else:
            status = response.get("status_info", {})
            if status.get("status_code", 0) == 0:
                return response
            if status.get("status_code") != -1 or attempt == 2:
                raise ValueError(f"平台请求失败：{' '.join(args[:3])}，状态 {status.get('status_code')}")
        time.sleep(attempt + 1)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError("导出地址重定向，无法核验下载来源")


def download(response, task_id):
    message = response["status_info"].get("status_msg", "")
    match = re.search(r"https://[^\s]+", message)
    link = response.get("zip_url") or response.get("excel_url") or (match and match[0])
    require(link, "CLI 未返回下载地址")
    url = urlsplit(link)
    require(url.scheme == "https" and url.netloc == "tosv.byted.org"
            and re.fullmatch(rf"/obj/pony-mia-tos/export/evaluation_score/MIA评估数据导出_{task_id}_\d+\.zip",
                             unquote(url.path)), "导出地址不属于当前任务的 MIA 文件目录")
    address = url._replace(path=quote(unquote(url.path))).geturl()
    with build_opener(NoRedirect).open(address, timeout=90) as stream:
        raw = stream.read(MAX_BYTES + 1)
    require(len(raw) <= MAX_BYTES, "导出 ZIP 超出大小限制")
    return io.BytesIO(raw)


def extract(source, target):
    if isinstance(source, Path) and source.suffix.lower() == ".csv":
        return source
    with zipfile.ZipFile(source) as archive:
        entries = [i for i in archive.infolist() if Path(i.filename).name == "评测明细.csv"]
        require(len(entries) == 1 and entries[0].file_size <= MAX_BYTES, "ZIP 缺唯一可用的评测明细.csv")
        target.write_bytes(archive.read(entries[0]))
    return target


def validate(cases, expected):
    calls = 0
    for row in cases:
        case = workflow["scoring_case"](row)
        session = case["source"]["session_id"]
        require(case["cycles"], f"{case['case_id']} 缺执行轮次")
        for cycle in case["cycles"]:
            key = (session, cycle["turn"])
            require(key in expected, "会话轮次重复或错位")
            expected.remove(key)
            trace = cycle["tool_calls"]
            require(cycle["output"] and isinstance(trace, list), f"{case['case_id']} 缺原始输出或工具记录")
            ids = set()
            for call in trace:
                ident = call.get("tool_call_id")
                require(ident and ident not in ids and call.get("name") and call.get("request") is not None
                        and (call.get("output") or call.get("error") or str(call.get("status")) == "3"),
                        f"{case['case_id']} 工具记录缺失或重复")
                ids.add(ident)
            calls += len(trace)
    require(not expected, "转换结果缺执行轮次")
    return calls


def from_link(link, out, cli, graph=None, downloads=None, explicit=None):
    space, task_id = parse_link(link)
    require(out.suffix.lower() == ".csv" and not out.exists(), "请使用新的 CSV 路径")
    route = command(cli, "version").get("mia_environment", {})
    current = command(cli, "doctor", "--verbose")["context"]["space_id"]
    require(str(current) == space, "链接空间与当前 CLI 空间不一致")
    print(f"MIA 空间 {space} · 路由 {route.get('tag') or route.get('type', '未标明')}", file=sys.stderr)
    def task(action, *args):
        return command(cli, "evaluation", "task", action, "--task-id", task_id, *args)
    info = task("get")
    meta = info["tasks"][task_id]
    require(int(meta["eval_type"]) == 4 and int(meta["version"]) > 0, "需要固定版本的 Agent 任务")
    motif = str(meta["motif_id"])
    require(motif.isdigit(), "缺少有效的业务 motif")
    with tempfile.TemporaryDirectory(prefix="mia-evidence-") as folder:
        tmp = Path(folder)
        task_path = tmp / "task.json"
        task_path.write_text(json.dumps(info))
        pages, received = [], 0
        while True:
            page = task("record-list", "--page", str(len(pages)+1), "--page-size", "20")
            path = tmp / f"records-{len(pages)}.json"
            path.write_text(json.dumps(page))
            pages.append(path)
            received += len(page["records"])
            if received >= int(page["total"]):
                break
            require(page["records"], "分页提前结束")
        records = workflow["records_from"](pages)
        require(all(str(r["status"]) in ("2", "3", "4") for r in records), "任务仍在执行或状态未知")
        expected = {(str(r["session_id"]), int(c["exec_cycle"])) for r in records if str(r["status"]) != "2"
                    for c in r["exec_cycles"] if int(c["exec_cycle"]) > 0}
        require(expected, "没有可转换的成功轮次")
        def sources():
            if explicit:
                yield "指定文件", explicit
                return
            yield "CLI 执行记录", None
            try:
                response = task("export", "--motif-id", motif, "--export-type", "3")
                yield "CLI 自动导出 ZIP", download(response, task_id)
            except (OSError, ValueError, KeyError) as exc:
                print(f"在线导出不可用（{type(exc).__name__}）", file=sys.stderr)
            if downloads:
                candidates = [*downloads.glob(f"MIA评估数据导出_{task_id}_*.zip"),
                              *downloads.glob(f"MIA评估数据导出_{task_id}_*/评测明细.csv")]
                for path in sorted(candidates, key=lambda f: f.stat().st_mtime, reverse=True):
                    if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(downloads.resolve()):
                        yield f"本地同任务导出 {path}", path
        if graph:
            workflow["workflow_input"](graph)
        for n, (label, source) in enumerate(sources()):
            candidate = tmp / f"result-{n}.csv"
            try:
                export = extract(source, tmp / "detail.csv") if source else None
                if export:
                    csv.field_size_limit(sys.maxsize)
                    with export.open(encoding="utf-8-sig", newline="") as f:
                        rows = list(csv.DictReader(f))
                    require(all(r["任务ID"] == task_id and r["MotifID"] == motif for r in rows), "任务或 motif 错位")
                    require(expected <= {(r["会话ID"],int(r["轮次"])) for r in rows}, "明细未覆盖全部有效会话")
                total, skipped = workflow["convert"](task_path, pages, export, candidate, graph)
                with candidate.open(encoding="utf-8", newline="") as f:
                    count = validate(csv.DictReader(f), expected.copy())
            except (ValueError, KeyError, TypeError, csv.Error, zipfile.BadZipFile, AttributeError) as exc:
                print(f"{label} 校验失败：{str(exc)[:100]}", file=sys.stderr)
                continue
            out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=out.parent) as staging:
                ready = Path(staging) / "scoring.csv"
                with open(ready, "xb", opener=workflow["private_file"]) as dest:
                    dest.write(candidate.read_bytes())
                os.link(ready, out)
            return dict(source=label, task=task_id, cases=total, skipped=skipped, calls=count, out=str(out.absolute()))
    raise ValueError("缺完整执行证据，请提供同任务原始 ZIP 或评测明细.csv")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("--cli", default="pony-mia")
    parser.add_argument("--graph", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--export", type=Path)
    parser.add_argument("--online-only", action="store_true")
    args = parser.parse_args()
    try:
        _, task_id = parse_link(args.url)
        out = args.out or Path(".eval") / f"mia-{task_id}-workflow.csv"
        print(json.dumps(from_link(args.url, out, args.cli, args.graph,
                                   None if args.online_only else Path.home() / "Downloads", args.export),
                         ensure_ascii=False))
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.exit(2, f"转换失败：{error}\n")
