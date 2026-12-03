"""统一规范、调度与worker指针文档回归；不启动代理、平台或模型。"""
import json
from pathlib import Path
import re
import unittest


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SKILL_ROOT = PLUGIN_ROOT / "skills/mia-eval"
REPO_ROOT = PLUGIN_ROOT.parents[1]


def document(relative):
    return (SKILL_ROOT / relative).read_text(encoding="utf-8")


class DispatchContractTests(unittest.TestCase):
    def test_entrypoint_uses_new_worker_all_dimensions_and_autonomous_concurrency(self):
        text = document("SKILL.md")
        for concept in ("全新 subagent", "全部内置与自定义维度", "返修复用原 worker", "效率优先", "自主调整并发", "滚动填槽"):
            with self.subTest(concept=concept):
                self.assertIn(concept, text)
        self.assertNotIn("并发数", re.search(r"argument-hint: (.*)", text).group(1))

    def test_no_default_three_or_user_concurrency_prompt_in_active_docs(self):
        paths = ("SKILL.md", "references/dispatch.md", "references/audit-rubric.md", "references/check-statistics.md")
        for relative in paths:
            with self.subTest(document=relative):
                self.assertIsNone(re.search(r"默认并发\s*3|最多并发\s*3|用户指定.*正整数 N", document(relative)))
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8").split("## MIA 评测链路审计", 1)[1].split("## 双平台 manifest", 1)[0]
        self.assertNotIn("并发=3", readme)
        self.assertIn("主 Agent 自主调整并发", readme)

    def test_support_and_sidecar_match_agent_and_workflow_scope(self):
        compatibility = json.loads((PLUGIN_ROOT / "compatibility.json").read_text(encoding="utf-8"))
        support = compatibility["skills"]["mia-eval"]
        requirements = "\n".join(support["environment_requirements"])
        for concept in ("Agent", "Workflow", "全新子代理", "全部维度", "自主调整并发", "实际容量", "滚动填槽", "audit_spec", "v4"):
            with self.subTest(concept=concept):
                self.assertIn(concept, requirements)
        self.assertNotIn("grilling", support.get("requires", []))
        sidecar = document("agents/openai.yaml")
        self.assertIn("allow_implicit_invocation: false", sidecar)
        self.assertIn("Workflow", sidecar)

    def test_dispatch_keeps_slots_until_actual_host_completion_and_limits_repair(self):
        text = document("references/dispatch.md")
        for concept in ("requested=max(1,len(case_keys))", "外部占用", "capacity", "允许 0", "全量目标", "有界", "缩容", "恢复", "status.available", "填满", "立即补位", "不等整批", "tune --requested", "attempt<2", "不增加 attempt"):
            with self.subTest(concept=concept):
                self.assertIn(concept, text)
        for event in ("reserve", "started --ordinal", "report-ready", "finished", "start-rejected", "repair-needed", "reserve-repair --worker-id", "resume --worker-id", "resume-rejected"):
            with self.subTest(event=event):
                self.assertIn(event, text)
        self.assertRegex(text, r"case_key\+ordinal.*核对")
        self.assertRegex(text, r"report-ready.*仍占槽位")
        self.assertRegex(text, r"finished.*实际宿主 completed")
        self.assertIn("返回数组位置不是身份", text)
        self.assertIn("权限", text)
        self.assertIn("阻塞全部剩余工作", text)

    def test_worker_uses_explicit_frozen_spec_and_same_rules_for_all_dimensions(self):
        text = document("references/dispatch.md")
        for pointer in ("runtime/audit-spec.json", "audit_spec_sha256", "report-contract.json", "worker-report-example.json", "axis-examples.json", "references/audit-rubric.md", "references/tool-call-scoring.md", "references/dimensions.md", "check-statistics.md"):
            with self.subTest(pointer=pointer):
                self.assertIn(pointer, text)
        for concept in ("verify-spec --spec", "--snapshot", "同一冻结规范", "不能依赖 Skill 隐式继承", "完整本例输入", "全部实际调用", "复合ID集合", "不只比数量", "已知调用无缺项", "全部注册ID", "packet_index绝对路径", "schema_version=4", "summary 对逐例 JSON"):
            with self.subTest(concept=concept):
                self.assertIn(concept, text)
        case_command = next(line for line in text.splitlines() if "render_report.py" in line and ' case ' in line)
        self.assertIn("--packet", case_command)
        self.assertIn("--audit-spec", case_command)
        self.assertIn("--audit-spec", text.split('render_report.py" site', 1)[1])
        self.assertIn("review-pages/cases", text)
        self.assertIn("无需复制或后处理HTML", text)

    def test_scoring_is_only_input_rejection_not_business_semantics(self):
        text = document("references/tool-call-scoring.md")
        for outcome, status in (("success", "pass"), ("no_error", "pass"), ("input_rejected", "fail"), ("non_input_error", "pass"), ("unknown", "unknown")):
            with self.subTest(outcome=outcome):
                self.assertIn("| " + outcome + " | " + status + " |", text)
        for concept in ("schema", "enum", "missing", "type", "Agent 实际入参", "业务语义", "不能改变", "无回包", "首次 fail 保留", "初次", "修正", "工具运行失败", "skill_read", "不造 calls", "unknown", "不平均案例比例", "9/10=90%", "已知调用正确率"):
            with self.subTest(concept=concept):
                self.assertIn(concept, text)
        self.assertNotIn("未核对必要前置便新增记录，**首次相应生成调用**为 fail", text)
        self.assertNotIn("归该查询的必要范围/结果处理为 fail", text)
        self.assertNotIn('"struggles"', text)

    def test_statistics_keep_builtin_custom_and_historical_denominators_separate(self):
        text = document("references/check-statistics.md")
        self.assertRegex(text, r"设计遵循率\s*=.*真实报告 checks.*pass.*可判定 checks")
        for concept in ("design_adherence_stats", "tool_adherence_stats", "statistics_schema_version=4", "统计 v3 保留原口径", "统计 v2", "evaluated", "pass＋fail", "不计通过率分母", "不伪造真实 checks 数", "占位", "全部选定 case", "unknown", "not_applicable", "不混设计", "权重总分", "pass/fail/insufficient", "不从检查推算调用"):
            with self.subTest(concept=concept):
                self.assertIn(concept, text)
        self.assertIn("check-statistics.md", document("SKILL.md"))
        self.assertIn("tool-call-scoring.md", document("SKILL.md"))
        self.assertIn("旧页与冻结快照保持原样", document("references/revisions.md"))
        self.assertNotIn("completion_gate", text)
        self.assertNotIn("smooth_rate", text)

    def test_dimensions_accept_simple_text_and_confirm_before_case_dispatch(self):
        text = document("references/dimensions.md")
        for concept in ("### 素材忠实性", "多个", "自然语言", "本地文件", "不用写 JSON", "必要时一次集中确认", "不开跑 case", "完整设计", "Agent/System/User/Skill/Tool", "节点、边、映射", "schema_version=1", "design_sources", "{id, standard}", "{id, name, standard, applicability, kind, scale}", "{min, max}", "scale=null", "measured", "无法确认适用", "unknown", "not_applicable", "不改变内置", "不擅自二值化"):
            with self.subTest(concept=concept):
                self.assertIn(concept, text)
        self.assertIn("不强行每轮提问", document("SKILL.md"))

    def test_freeze_input_citations_and_workflow_readonly_are_explicit(self):
        dispatch = document("references/dispatch.md")
        acquisition = document("references/acquisition.md")
        for concept in ("物理绝对路径", "拒绝符号链接", "0700", "为空或只含 acquisition", "task.json", "source+locator", "input-index", "verify-citations", "--audit-spec", "verify-spec", "unchecked"):
            with self.subTest(concept=concept):
                self.assertIn(concept, dispatch)
        for concept in ("--input", "根类型", "RFC6901", "哈希", "locator", "workflow get", "workflow debug-result", "不调用 debug-submit/execute", "节点执行 ID 复合键", "不假定伪 message_id"):
            with self.subTest(concept=concept):
                self.assertIn(concept, acquisition)

    def test_rubric_preserves_anonymous_scope_actions_pagination_and_three_checks(self):
        text = document("references/audit-rubric.md")
        for concept in ("范围对照（匿名合成）", "动作对照（匿名合成）", "分页对照（匿名合成）", "实际新增的独立目的", "生成/push 参数", "正常任务介绍", "有据短关怀", "思考", "不能证明新增或发送", "固定设计明确要求", "next_cursor", "同范围完整替代", "不推断隐藏页", "超出范围的细则不形成 fail", "另一轮用户明确包含", "audit_spec.checks 全部 ID", "identity", "design", "tool_usage", "non_input_error", "outcome 仍 success", "dimension_id", "motif_flow", "platform_context", "custom_dimension"):
            with self.subTest(concept=concept):
                self.assertIn(concept, text)
        self.assertNotIn("completion_gate", text)
        self.assertNotIn("smoothness", text)
        self.assertNotIn("struggles", text)
        self.assertEqual(re.findall(r"^### (\w+)：", text, re.MULTILINE), ["identity", "design", "tool_usage"])
        self.assertNotIn("completion_criteria", text)
        self.assertNotIn("流程完成率", text)
        self.assertIn("报告修订", text)

    def test_acceptance_covers_new_versions_and_finite_queue_regressions(self):
        text = document("references/acceptance.md")
        for concept in ("statistics", "版本2", "版本4", "冻结统计v3", "v4", "input_rejected", "non_input_error", "三内置项", "自定义binary", "score/count/ratio", "attempt<2", "报告与退出", "自动目标", "恢复", "原worker", "summary", "精确调用集合"):
            with self.subTest(concept=concept):
                self.assertIn(concept, text)


if __name__ == "__main__":
    unittest.main()
