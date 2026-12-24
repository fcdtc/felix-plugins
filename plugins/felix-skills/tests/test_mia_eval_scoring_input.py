"""评分 Workflow 的 CSV、映射与历史报告兼容回归。"""
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / 'skills' / 'mia-eval' / 'scripts' / 'workflow_eval.py'
RUBRIC = '''## 统一评分规则
仅据证据判定。

## 一、匿名维度
### A1 示例判定
**口径** 二元 · **适用** 每例 · **不适用** 无 · **未知** 缺证 · **配对** 案例

- **通过**：有证据。
- **不通过**：证据显示不满足。
'''


class ScoringInputTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.agent = self.put('agent.json', {'tasks': {'10': {
            'eval_type': 4, 'version': 5, 'motif_id': '101', 'dataset_info': {'dataset_id': '51'},
            'agent_eval_config': {'agent_id': '1011'},
        }}})
        self.agent_records = self.put('agent-page.json', {'total': 1, 'records': [self.agent_row(1)]})

    def put(self, name, data):
        p = self.root / name
        p.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        return p

    def agent_row(self, number):
        return {'task_id': '10', 'session_id': str(10 + number), 'data_id': str(number),
                'data_item': {'item_id': str(number), 'data': '[{"scene":"匿名场景"}]'},
                'exec_cycles': [{'exec_cycle': 0}, {'exec_cycle': 1, 'status': 3}]}

    def graph(self, name='user_input', *, top=None, version=4, start_type=1):
        if top is None:
            top = [{'name': name, 'type_list': [1]}]
        return self.put('graph.json', {'status_info': {'status_code': 0}, 'graph_list': [{
            'id': '9001', 'motif_id': '5001', 'version': version, 'graph_param': {'input_params': top},
            'nodes': [{'node_type': 1, 'schema': {'output_params': [{'name': name, 'param_type': start_type}]}}],
        }]})

    def invoke(self, *args, fail=None):
        command = [sys.executable, '-I', '-B', str(SCRIPT), *map(str, args)]
        result = subprocess.run(command, cwd=self.root, capture_output=True, text=True, encoding='utf-8')
        if fail is None:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn(fail, result.stderr)
            self.assertEqual(result.stdout, '')
        return result.stdout

    def convert(self, output, *args, fail=None):
        return self.invoke('convert', '--task', self.agent, '--records', self.agent_records, '--out', output, *args, fail=fail)

    def make_csv(self, name, fields, rows):
        path = self.root / name
        with path.open('w', encoding='utf-8-sig', newline='') as file:
            writer = csv.writer(file)
            writer.writerow(fields)
            writer.writerows(rows)
        return path

    def case_wire(self, cid='10:1', **extra):
        return json.dumps({'case_id': cid, 'original_input': [{'scene': '匿名场景'}],
                           'cycles': [{'tool_calls': []}], 'source': {'task_id': '10'}, **extra}, ensure_ascii=False)

    def test_convert_default_reads_large_export_and_preserves_wire(self):
        long_text = '证据"\n' + 'x' * 160_000 + '![占位](none) ![原图](https://example.test/a.jpg)'
        export = self.make_csv('明细.csv', ['任务ID','会话ID','轮次','输出','工具调用结果'],
                               [['10','11',1,long_text,'[]']])
        self.convert('scoring.csv', '--export', export)
        path = self.root / 'scoring.csv'
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        limit = csv.field_size_limit(sys.maxsize)
        try:
            with path.open(encoding='utf-8', newline='') as f:
                reader = csv.DictReader(f)
                self.assertEqual(reader.fieldnames, ['case_id','user_input'])
                row, = reader
        finally:
            csv.field_size_limit(limit)
        self.assertEqual(row['case_id'], '10:1')
        self.assertIn(r'\u0021[占位]', row['user_input'])
        self.assertIn('![原图](https://example.test/', row['user_input'])
        self.assertEqual(json.loads(row['user_input'])['cycles'][0]['output'], long_text)
        result = json.loads(self.invoke('preflight', '--graph', self.graph(), '--csv', path))
        self.assertEqual(result['mapping'], {'user_input': 'user_input'})
        self.assertEqual(result['rows'], 1)
        self.convert('scoring.csv', fail='File exists')

    def test_convert_skips_failed_cases_and_their_export_rows(self):
        first = self.agent_row(1)
        first.update(status=3, exec_cycles=[{'exec_cycle':0}, {'exec_cycle':1, 'status':3,
                    'agent_tool_calls':[{'tool_call_id':'call-1','output':'工具超时'}]}])
        failed = {'data_id':'2','task_id':'10','session_id':'12','status':'2','data_item':None}
        last = dict(self.agent_row(3), status=4)
        self.put('agent-page.json', {'total':3,'records':[first,failed,last]})
        header = ['任务ID','会话ID','轮次','输出','工具调用结果','整体评价-goodbad']
        rows = [['10','11',1,'保留输出','','bad'], ['10','12','坏轮次','不应读取','{','']]
        export = self.make_csv('明细.csv', header, rows)
        result = self.convert('scoring.csv', '--export', export)
        self.assertIn('已转换 2 例，跳过 1 个执行失败案例', result)
        with (self.root/'scoring.csv').open(encoding='utf-8', newline='') as stream:
            kept = list(csv.DictReader(stream))
        self.assertEqual([r['case_id'] for r in kept], ['10:1','10:3'])
        cycle, = json.loads(kept[0]['user_input'])['cycles']
        self.assertEqual(cycle['output'], '保留输出')
        self.assertEqual(cycle['tool_calls'][0]['output'], '工具超时')
        self.assertIn('跳过 1 个执行失败案例', self.convert('without-export.csv'))
        export = self.make_csv('明细.csv', header, rows + [['10','99',1,'无关会话','','']])
        self.convert('mismatch.csv','--export',export,fail='CSV 有未匹配轮次')
        self.assertFalse((self.root/'mismatch.csv').exists())

    def test_convert_all_failed_does_not_write_csv(self):
        self.put('agent-page.json', {'total':1, 'records':[{'data_id':'1','task_id':'10','status':2}]})
        self.convert('empty.csv', fail='已跳过 1 个执行失败案例')
        self.assertFalse((self.root/'empty.csv').exists())

    def test_convert_uses_exact_target_name_and_accepts_legacy_mapping(self):
        target = self.graph('evidence_json')
        self.convert('target.csv', '--graph', target)
        result = json.loads(self.invoke('preflight','--graph',target,'--csv','target.csv'))
        self.assertEqual(result, {'graph_id':'9001','motif_id':'5001','version':4,
                                  'input':'evidence_json','rows':1,'mapping':{'evidence_json':'evidence_json'}})
        legacy = self.make_csv('legacy.csv',['case_id','case_json'],[['10:1',self.case_wire()]])
        result = json.loads(self.invoke('preflight','--graph',target,'--csv',legacy))
        self.assertEqual(result['mapping'], {'evidence_json': 'case_json'})

    def test_missing_top_level_is_not_fixed_by_matching_csv_header(self):
        target = self.graph(top=[])
        self.convert('scoring.csv')
        self.invoke('preflight','--graph',target,'--csv','scoring.csv',fail='工作流顶层未声明 user_input')
        self.convert('blocked.csv','--graph',target,fail='改 CSV 无效')
        self.assertFalse((self.root/'blocked.csv').exists())
        target = self.graph(top=[{'name':'other','type_list':[1]}])
        self.invoke('preflight','--graph',target,fail='与 Start 一致')
        target = self.graph(start_type=2)
        self.invoke('preflight','--graph',target,fail='Start 必须恰有一个字符串出参')

    def test_draft_gate_is_read_only_and_batch_requires_published(self):
        target = self.graph(version=-1)
        actual = json.loads(self.invoke('preflight','--graph',target))
        self.assertEqual(actual['version'],-1)
        self.assertNotIn('mapping', actual)
        self.convert('scoring.csv')
        self.invoke('preflight','--graph',target,'--csv','scoring.csv',fail='固定发布版本')

    def test_rejects_split_ambiguous_mismatched_or_oversize_csv(self):
        target = self.graph()
        wire = self.case_wire()
        for headings, rows, error in (
            (['case_id','case_json_01','case_json_02'],[['10:1',wire,'']], '不能使用分段列'),
            (['case_id','user_input','case_json'],[['10:1',wire,wire]], '唯一证据列'),
            (['case_id','user_input','user_input'],[['10:1',wire,wire]], '重复表头'),
            (['case_id','unknown_column'],[['10:1',wire]], '不匹配工作流入参'),
            (['case_id','user_input'],[['10:2',wire]], '案例 ID 错位'),
            (['case_id','user_input'],[['10:1',wire],['10:1',wire]], '重复案例 ID'),
            (['case_id','user_input'],[['10:1',self.case_wire(extra='测' * 230_000)]], '超过 MIA 单行数据限制'),
        ):
            with self.subTest(headings=headings,error=error):
                path = self.make_csv('check.csv',headings,rows)
                self.invoke('preflight','--graph',target,'--csv',path,fail=error)
        self.convert('not-scoring.xlsx',fail='只交付 CSV')

    def test_report_reads_legacy_default_and_target_evidence_without_rewriting(self):
        task = self.put('score-task.json', {'tasks': {'20': {'version': 4, 'eval_type': 1, 'motif_id': '5001'}}})
        rubric = self.root/'rubric.md'
        rubric.write_text(RUBRIC, encoding='utf-8')
        score = json.dumps({'A1':json.dumps({'code':'A1','value':'通过','reason':'匿名证据','items':[]},ensure_ascii=False)},ensure_ascii=False)
        for idx, column in enumerate(('case_json','user_input','evidence_json'),1):
            row = self.agent_row(idx)
            row.update(task_id='20',exec_cycles=[{'exec_cycle':1,'status':3,'output':score}])
            row['data_item']['data'] = json.dumps([{'case_id':'10:1',column:self.case_wire()}])
            records=self.put('score-page.json',{'total':1,'records':[row]})
            before=records.read_bytes()
            out=f'report-{idx}.html'
            self.invoke('report','--task',task,'--records',records,'--rubric',rubric,'--out',out,'--space-id',1)
            self.assertEqual(records.read_bytes(),before)
            stat=json.loads((self.root/f'report-{idx}.workflow.json').read_text(encoding='utf-8'))
            self.assertEqual(stat['cases'][0]['ratings']['A1']['status'],'pass')
            self.assertEqual(stat['cases'][0]['case_id'],'10:1')
        row['data_item']['data']=json.dumps([{'case_id':'10:1','case_json':self.case_wire(),'user_input':self.case_wire()}])
        records=self.put('score-page.json',{'total':1,'records':[row]})
        self.invoke('report','--task',task,'--records',records,'--rubric',rubric,'--out','ambiguous.html',fail='证据列缺失或有歧义')
        self.assertFalse((self.root/'ambiguous.html').exists())
