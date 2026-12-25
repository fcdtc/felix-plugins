import json
import re

RULES = __EVIDENCE_RULES__

def parse(value):
    if isinstance(value, str) and value.strip()[:1] in ('{','['):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value

def process(ctx, log_print):
    source = json.loads(ctx['user_input'])
    results = {}
    for code, rule in RULES.items():
        fields = rule['fields']
        wanted = set(rule['tools'])
        timeline = rule['timeline']
        final = rule['final']
        cycles = []
        for turn in source['cycles']:
            calls = []
            omitted = []
            for i, call in enumerate(turn.get('tool_calls') or [], 1):
                name = call['name']
                full = name in wanted or ('*' in wanted and name not in ('skill_read', 'skill_read_file'))
                if not full and not timeline and not call.get('error') and call.get('status') != 3:
                    omitted.append(i)
                    continue
                row = {'ordinal':i, 'name':name}
                for key in ('tool_call_id','status','error','start_time','end_time','latency_ms'):
                    if key in call:
                        row[key] = call[key]
                req = parse(call.get('request'))
                if full:
                    row.update(request=req, output=parse(call.get('output')))
                    row['return_recorded'] = call.get('output') not in (None, '')
                else:
                    req = req if isinstance(req, dict) else {}
                    compact = ('skill_name','path','channel','artifact_type','artifact_ids','send_at',
                               'task_id','record_ids','start_date','end_date','start_time','end_time','call_count')
                    row['request_fields'] = {k:req[k] for k in compact if k in req}
                    row['return_recorded'] = call.get('output') not in (None,'')
                    row['body_omitted'] = True
                calls.append(row)
            cycle = dict(turn=turn['turn'], execution_status=turn.get('execution_status'),
                         execution_error=turn.get('execution_error'),
                         trace_available=turn.get('tool_calls') is not None, tool_calls=calls,
                         omitted_ordinals=omitted, original_call_count=len(turn.get('tool_calls') or []))
            if final:
                cycle['final_output'] = turn.get('output')
            cycles.append(cycle)
        value = dict(case_id=source['case_id'], indicator=code, input=[{k:r[k] for k in fields if k in r}
                     for r in source['original_input']], cycles=cycles)
        # Escape non-address Markdown image placeholders before MIA interprets model input.
        wire = json.dumps(value, ensure_ascii=False, separators=(',',':'))
        results[code] = re.sub(r'!(?=\[[^\]]{0,80}\]\((?!https?://|data:))', lambda match: chr(92)+'u0021', wire)
    log_print('已组装 '+str(len(results))+' 个维度的证据')
    return results
