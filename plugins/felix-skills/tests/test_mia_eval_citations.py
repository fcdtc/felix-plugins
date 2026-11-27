"""报告CLI与packet引用校验桥接；只用匿名合成文件，无网络/模型。"""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'skills/mia-eval/scripts/render_report.py'
SPEC = importlib.util.spec_from_file_location('mia_eval_citation_render', SCRIPT)
renderer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(renderer)


class CitationBridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        # 保留真实历史桥接回归，不把 schema4 的 packet 门禁套在旧 v3 示例。
        self.manifest, reports, _ = renderer.demo_data(version=3)
        self.report = reports['pass']
        self.write('manifest.json', self.manifest)

    def write(self, name, value):
        path = self.root / name
        path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
        return path

    def fixture(self, value, locator, source='input'):
        path = self.write('input.json', value)
        self.write('index.json', {'sources': {'input': {
            'path': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
            'root_type': 'array' if isinstance(value, list) else 'object'}}})
        self.report['evidence_index'][0].update(source=source, locator=locator)
        self.write('report.json', self.report)

    def command(self):
        return subprocess.run([sys.executable, '-I', '-B', str(SCRIPT), 'case',
                               '--manifest', str(self.root / 'manifest.json'),
                               '--report', str(self.root / 'report.json'),
                               '--packet', str(self.root / 'index.json'),
                               '--out', str(self.root / 'cases/pass.html')],
                              cwd=self.root, capture_output=True, text=True)

    def test_root_locator_valid_for_all_report_versions(self):
        for version in (1, 2, 3, 4):
            manifest, reports, _ = renderer.demo_data(version)
            reports['pass']['evidence_index'][0]['locator'] = ''
            renderer.validate_case(reports['pass'], manifest)

    def test_cli_accepts_object_root_and_does_not_load_planted_module(self):
        self.fixture({'user_input': '匿名请求'}, '')
        (self.root / 'json.py').write_text('raise RuntimeError("不应加载下载目录模块")', encoding='utf-8')
        result = self.command()
        self.assertEqual(result.returncode, 0, result.stderr)
        verification = json.loads(result.stdout)['citation_verification']
        self.assertEqual(verification['checked_count'], 1)
        self.assertTrue(verification['complete'])
        self.assertEqual(verification['checked'][0]['locator'], [''])
        self.assertTrue((self.root / 'cases/pass.html').is_file())

    def test_cli_resolves_array_input_and_nested_json_pointer(self):
        self.fixture([{'payload': json.dumps({'a/b~': '匿名输入'})}], '["/0/payload", "/a~1b~0"]')
        result = self.command()
        self.assertEqual(result.returncode, 0, result.stderr)
        checked = json.loads(result.stdout)['citation_verification']['checked'][0]
        self.assertEqual(checked['type'], 'string')

    def test_cli_rejects_bad_pointer_before_writing_html(self):
        self.fixture([{'user_input': '匿名请求'}], '/user_input')
        result = self.command()
        self.assertEqual(result.returncode, 2)
        self.assertIn('引用校验失败', result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        self.assertFalse((self.root / 'cases/pass.html').exists())

    def test_cli_rejects_source_hash_change_before_writing_html(self):
        self.fixture({'user_input': '匿名请求'}, '/user_input')
        self.write('input.json', {'user_input': '更新后的匿名请求'})
        result = self.command()
        self.assertEqual(result.returncode, 2)
        self.assertIn('哈希变化', result.stderr)
        self.assertFalse((self.root / 'cases/pass.html').exists())

    def test_cli_reports_unregistered_rule_source_as_unchecked(self):
        self.fixture({}, 'L1', source='unregistered-rule.md')
        result = self.command()
        self.assertEqual(result.returncode, 0, result.stderr)
        verification = json.loads(result.stdout)['citation_verification']
        self.assertEqual(verification['checked_count'], 0)
        self.assertFalse(verification['complete'])
        self.assertEqual(verification['unchecked'][0]['source'], 'unregistered-rule.md')

    def current_fixture(self):
        design = self.write('design.json', {'prompt': '匿名用户已确认设计'})
        spec = {'schema_version': 1,
                'target': {'motif_type': 'agent', 'motif_id': 'anonymous-motif', 'agent_id': 'anonymous-agent', 'graph_id': '', 'version': 'draft'},
                'focus': ['匿名确认范围'], 'exclusions': [],
                'design_sources': [{'source': str(design), 'sha256': hashlib.sha256(design.read_bytes()).hexdigest()}],
                'checks': [{'id': key, 'standard': '匿名用户确认标准 ' + key} for key in ('identity', 'design', 'tool_usage', 'execution')],
                'dimensions': []}
        source = self.write('approved-spec.json', spec)
        prepare_script = SCRIPT.with_name('prepare_audit.py')
        frozen = subprocess.run([sys.executable, '-I', '-B', str(prepare_script), 'freeze', '--skill-root', str(SCRIPT.parent.parent),
                                 '--run-dir', str(self.root / 'run'), '--audit-spec', str(source)],
                                capture_output=True, text=True)
        self.assertEqual(frozen.returncode, 0, frozen.stderr)
        runtime = self.root / 'run/runtime'
        self.spec_path = runtime / 'audit-spec.json'
        approved = json.loads(self.spec_path.read_text(encoding='utf-8'))
        self.manifest, self.report = renderer.example_for_spec(approved)
        case = self.manifest['cases'][0]
        self.report['packet_index'] = str(self.root / 'index.json')
        source = self.write('input.json', {'anonymous': '匿名运行证据'})
        for item in self.report['evidence_index']:
            item.update(source='input', locator='')
        calls = self.report['tool_usage_review']['calls']
        tools = [{'message_id': c['message_id'], 'tool_call_id': c['tool_call_id'], 'missing_fields': []} for c in calls]
        self.write('tool-calls.json', tools)
        self.write('index.json', {'files': {'tool_calls': 'tool-calls.json'}, 'history_complete': True,
                                 'messages': [{'message_id': mid, 'identity': {'session_id': case['session_id']}, 'missing_fields': []} for mid in case['message_ids']],
                                 'sources': {'input': {'path': str(source), 'sha256': hashlib.sha256(source.read_bytes()).hexdigest(), 'root_type': 'object'}}})
        self.write('manifest.json', self.manifest)
        self.write('report.json', self.report)

    def current_command(self):
        return subprocess.run([sys.executable, '-I', '-B', str(SCRIPT), 'case',
                               '--manifest', str(self.root / 'manifest.json'), '--report', str(self.root / 'report.json'),
                               '--audit-spec', str(self.spec_path), '--packet', str(self.root / 'index.json'),
                               '--out', str(self.root / ('cases/' + self.report['case_key'] + '.html'))],
                              capture_output=True, text=True)

    def test_schema4_cli_checks_confirmed_spec_citations_and_registered_inventory(self):
        self.current_fixture()
        result = self.current_command()
        self.assertEqual(result.returncode, 0, result.stderr)
        validation = json.loads(result.stdout)
        self.assertTrue(validation['citation_verification']['complete'])
        self.assertEqual(validation['citation_verification']['checked_count'], len(self.report['evidence_index']))
        self.assertTrue((self.root / ('cases/' + self.report['case_key'] + '.html')).is_file())

    def test_schema4_cli_rejects_same_length_wrong_inventory_id_before_html(self):
        self.current_fixture()
        tools = json.loads((self.root / 'tool-calls.json').read_text())
        self.assertTrue(tools)
        tools[0]['tool_call_id'] = 'same-count-wrong-id'
        self.write('tool-calls.json', tools)
        result = self.current_command()
        self.assertEqual(result.returncode, 2)
        self.assertIn('调用复合 ID 集合', result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        self.assertFalse((self.root / ('cases/' + self.report['case_key'] + '.html')).exists())

    def test_schema4_cli_rejects_frozen_resource_tamper_before_html(self):
        self.current_fixture()
        design = self.spec_path.parent / 'design/design-0001.json'
        design.write_text('{"anonymous":"changed"}')
        result = self.current_command()
        self.assertEqual(result.returncode, 2)
        self.assertIn('哈希', result.stderr)
        self.assertFalse((self.root / ('cases/' + self.report['case_key'] + '.html')).exists())


if __name__ == '__main__':
    unittest.main()
