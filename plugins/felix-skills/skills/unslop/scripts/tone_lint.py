#!/usr/bin/env python3
"""用固定规则提示中文措辞；只读文本，不判断作者、不自动改稿。"""

from __future__ import annotations

import argparse
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
import re
import sys
from typing import NamedTuple


class Rule(NamedTuple):
    number: int
    pattern: re.Pattern[str]
    suggestion: str
    sample: str


class Warning(NamedTuple):
    line: int
    rule: int
    excerpt: str
    suggestion: str


# 编号对应 SKILL.md；这些命中只是复核线索，不是错误或 AI 来源证据。
RULES = (
    Rule(5, re.compile(r"(?:专家|业内|业界|行业)(?:普遍)?(?:认为|表示|指出)|(?:有|相关|多项|大量)研究(?:均)?(?:表明|显示|指出)|(?:很多|不少|部分)用户(?:认为|表示|反馈)"),
         "核对具体来源；没有来源时不要把模糊归属改成已证实的事实。", "业内普遍认为，这种方案更好。"),
    Rule(7, re.compile(r"赋能|助力|全方位|多维度|充分彰显|焕发活力"),
         "说明材料支持的具体动作或效果；没有实际含义时删减。", "平台为团队赋能。"),
    Rule(20, re.compile(r"当然可以[！!。]?|希望这对你有帮助|(?:如果|若)还有.{0,8}(?:问题|需要).{0,8}(?:告诉我|联系我)|找到了罪魁祸首"),
         "成稿中清理聊天开场、收尾和表演式反应，保留必要的下一步。", "希望这对你有帮助。"),
    Rule(22, re.compile(r"这是一个(?:非常|很)?好的问题|你说得(?:完全|非常)?正确"),
         "直接回应内容，复核是否需要这句赞美。", "这是一个非常好的问题！"),
    Rule(23, re.compile(r"值得注意的是|需要指出的是|众所周知|在(?:当今|当前).{0,16}(?:时代|背景|环境)下?|随着.{0,16}(?:不断|持续)(?:发展|演变|变化)"),
         "删去不提供背景或关系信息的铺垫。", "在当今快速发展的时代，我们需要改变。"),
    Rule(24, re.compile(r"(?:可能|也许|大概|或许|在某种程度上).{0,8}(?:可能|也许|大概|或许|在某种程度上)"),
         "合并重复的保留词，保留证据不足时必要的不确定性。", "可能也许会更快。"),
    Rule(25, re.compile(r"未来可期|让我们拭目以待|(?:开启|谱写).{0,8}新(?:的)?篇章"),
         "以已有的结果或计划收尾；没有新信息就结束。", "这个版本开启了新的篇章。"),
    Rule(26, re.compile(r"底座|抓手|闭环|飞轮|北极星|护城河"),
         "核对是否为准确术语；否则用已有材料说明组件、步骤或反馈过程。", "用数据闭环建立增长飞轮。"),
    Rule(30, re.compile(r"显著|大幅|极大地|有效地|秒出|封神|炸裂|王炸|绝杀|(?:100\s*[%％]|百分百).{0,6}(?:可靠|安全|成功|保证)|永不.{0,4}(?:失败|出错)|完全解决"),
         "核对程度、条件和证据；保留真实数字，不补造测量结果。", "这个功能百分百可靠，永不失败。"),
    Rule(32, re.compile(r"焊死|喂给|摸透.{0,6}脾气|数据一路畅行"),
         "复核拟人和比喻是否妨碍理解，用已有材料说明实际机制。", "我们摸透了模型的脾气。"),
    Rule(34, re.compile(r"通俗易懂|掰开揉碎|经常有人问|常被问到|很多人不知道|大家都遇到过"),
         "直接解释内容；读者提问或共同经历需要材料支持。", "经常有人问，这个功能怎么用？"),
    Rule(35, re.compile(r"顺手|说白了|拿捏|翻车|白折腾"),
         "结合作者语气复核口语和口癖，不机械换词或改成另一套口癖。", "说白了，就是顺手把流程拿捏了。"),
)
CONTRAST = re.compile(r"(?:不是|并非|不去|不会|不让)[^。！？\n]{1,28}?而是")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
INLINE_CODE = re.compile(r"(?<!`)(`+)(?!`)(.*?)\1(?!`)")
LINK = re.compile(r"(!?\[[^\]\n]*\])\([^\n)]*\)")
REFERENCE_LINK = re.compile(r"(\[[^\]\n]*\])\[[^\]\n]*\]")
REFERENCE_DEFINITION = re.compile(r"^ {0,3}\[[^\]]+\]:\s*\S+")
URL = re.compile(r"<(?:https?://|mailto:)[^>]*>|(?:https?://|mailto:)\S+")


class VisibleHTML(HTMLParser):
    """保留正文原行号，跳过 HTML 标签、注释及代码/样式内容。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.hidden: list[str] = []
        self.parts: dict[int, list[str]] = {}

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in {"script", "style", "pre", "code"}:
            self.hidden.append(tag)

    def handle_startendtag(self, tag: str, attrs: list) -> None:
        pass

    def handle_endtag(self, tag: str) -> None:
        if tag in self.hidden:
            # 只关闭对应标签，避免把 </style> 当成 </script>。
            index = len(self.hidden) - 1 - self.hidden[::-1].index(tag)
            del self.hidden[index:]

    def handle_data(self, data: str) -> None:
        if self.hidden:
            return
        line, _ = self.getpos()
        for offset, part in enumerate(data.split("\n")):
            self.parts.setdefault(line + offset, []).append(part)

    def handle_entityref(self, name: str) -> None:
        self._append_entity(f"&{name};")

    def handle_charref(self, name: str) -> None:
        self._append_entity(f"&#{name};")

    def _append_entity(self, entity: str) -> None:
        if not self.hidden:
            # &#10; 等实体不改变源码的实际行号。
            line, _ = self.getpos()
            self.parts.setdefault(line, []).append(unescape(entity))


def visible_lines(text: str) -> list[tuple[int, str]]:
    """提取常见 Markdown / HTML 正文；不是完整的 Markdown 解析器。"""
    lines = text.splitlines()
    frontmatter_end = -1
    if lines and lines[0].strip() == "---":
        frontmatter_end = next(
            (i for i in range(1, len(lines)) if lines[i].strip() in {"---", "..."}),
            -1,
        )
    prepared = []
    fence_char, fence_length = "", 0
    for index, line in enumerate(lines):
        if index <= frontmatter_end:
            prepared.append("")
            continue
        match = FENCE.match(line)
        if fence_char:
            if (match and match[1][0] == fence_char
                    and len(match[1]) >= fence_length and not match[2].strip()):
                fence_char = ""
            prepared.append("")
            continue
        if match:
            fence_char, fence_length = match[1][0], len(match[1])
            prepared.append("")
            continue
        if REFERENCE_DEFINITION.match(line):
            prepared.append("")
            continue
        line = INLINE_CODE.sub(" ", line)
        line = LINK.sub(r"\1", line)
        line = REFERENCE_LINK.sub(r"\1", line)
        prepared.append(URL.sub(" ", line))
    parser = VisibleHTML()
    parser.feed("\n".join(prepared))
    parser.close()
    return [
        (line, excerpt)
        for line, parts in sorted(parser.parts.items())
        if (excerpt := re.sub(r"\s+", " ", "".join(parts)).strip())
    ]


def find_warnings(text: str) -> list[Warning]:
    lines = visible_lines(text)
    warnings = [
        Warning(line, rule.number, excerpt, rule.suggestion)
        for line, excerpt in lines
        for rule in RULES
        if rule.pattern.search(excerpt)
    ]
    contrasts = [(line, excerpt, len(CONTRAST.findall(excerpt)))
                 for line, excerpt in lines]
    if sum(count for _, _, count in contrasts) >= 2:
        warnings.extend(
            Warning(line, 9, excerpt, "复核反差句式是否重复；真实区别保留，不按次数强制删除。")
            for line, excerpt, count in contrasts if count
        )
    return sorted(warnings, key=lambda warning: (warning.line, warning.rule))


def self_test() -> int:
    failures = []
    for rule in RULES:
        if not any(warning.rule == rule.number for warning in find_warnings(rule.sample)):
            failures.append(f"规则 {rule.number} 未命中内置样例")
    contrast = "不是随意调整，而是按记录修改。\n不会覆盖原稿，而是保存副本。"
    if [w.line for w in find_warnings(contrast) if w.rule == 9] != [1, 2]:
        failures.append("重复反差句式未按原行号提示")
    clean = "我在本机试用了这个功能，感觉更方便。\n可能与缓存有关。\n100% 的测试通过。\n数学中的向量表示方向和大小。"
    if find_warnings(clean):
        failures.append("普通叙述样例产生了提示")
    protected = "---\ntitle: 赋能\n---\n```text\n王炸\n```\n~~~\n封神\n~~~\n`闭环` <code>赋能</code>\n<script>封神</script><style>王炸</style>\n<!-- 赋能 -->\n[资料](https://example.com/赋能)"
    if find_warnings(protected):
        failures.append("代码、元数据或链接目标未被跳过")
    for failure in failures:
        print(f"FAIL  {failure}")
    if not failures:
        print("PASS  内置规则与正文提取自测通过（不代表文章质量通过）。")
    return int(bool(failures))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="*", metavar="文件", help="UTF-8 文件，可传多个；- 表示标准输入")
    parser.add_argument("--self-test", action="store_true", help="运行内置自测，不扫描输入文件")
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    if not args.files:
        parser.error("请提供文件路径或 -，也可使用 --self-test")
    total = 0
    failed = False
    for name in args.files:
        try:
            text = sys.stdin.read() if name == "-" else Path(name).read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            print(f"ERROR  {name}: 无法读取文本：{exc}", file=sys.stderr)
            failed = True
            continue
        warnings = find_warnings(text)
        total += len(warnings)
        for warning in warnings:
            print(f"WARN  {name}:{warning.line} [规则 {warning.rule}] {warning.excerpt}")
            print(f"      {warning.suggestion}")
    if not failed and not total:
        print("PASS  未命中内置措辞规则；仍需通读复核。")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
