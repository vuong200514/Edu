"""Provider-independent terminal function, handled locally and never sent to MCP."""
import json
import re

from .report_tables import displayable
from .verify import REVIEW, WARNING

FINISH = {
    'name': 'finish',
    'description': "End the turn. Give a concise answer in the language of the user's latest message and the ordered result_id values to display. For requested lists select their result_id even with a partial or empty preview. table_rows is the available count. Never select a query you ran only to check totals or coverage. Use [] for prose only. Call alone.",
    'inputSchema': {
        'type': 'object',
        'properties': {
            'answer': {'type': 'string', 'minLength': 1},
            'tables': {'type': 'array', 'items': {'type': 'integer'}},
        },
        'required': ['answer', 'tables'],
        'additionalProperties': False,
    },
}


ASKING_FINISH = dict(FINISH, inputSchema=dict(FINISH['inputSchema'], properties=dict(
    FINISH['inputSchema']['properties'],
    choices={
        'type': 'array', 'items': {'type': 'string'}, 'minItems': 2, 'maxItems': 4,
        'description': 'Only when answer is a question back to the user. Each item is one complete question the user could send as is.',
    })))
ASKING = (
    'If the request has readings that give different figures and neither the conversation nor the scope settles it, '
    'do not guess. When two or three readings fit in one short answer, give them all with their names. Otherwise '
    'finish with one short question in answer, tables [] and 2 to 4 choices. '
    'A missing term or year is not a reason to ask: use the default and name it in the answer.'
)
ASKED = 'You asked back in the previous turn. Do not ask again: take the most likely reading and name it in the answer.'


def _good_choices(choices, ids, review):
    return (isinstance(choices, list) and 2 <= len(choices) <= 4 and ids == [] and review is not None and review.may_ask
            and all(isinstance(c, str) and 0 < len(c.strip()) <= 200 for c in choices)
            and len({c.strip().lower() for c in choices}) == len(choices))


def finish_turn(calls, steps, usage, *, last=False, truncated=False):
    """Return None for more tools, a final tuple on success, or False for one forced repair."""
    finals = [args for name, args in calls if name == 'finish']
    if not finals and calls and not last and not truncated:
        return None
    body = finals[0] if len(finals) == len(calls) == 1 else None
    if isinstance(body, str):
        try:
            body = json.loads(body)
        except ValueError:
            body = None
    if isinstance(body, dict) and set(body) - {'choices', 'progress'} == {'answer', 'tables'} and not truncated:
        answer, ids, choices = body['answer'], body['tables'], body.get('choices') or []
        review = REVIEW.get()
        if (isinstance(answer, str) and answer.strip() and not re.search(r'(?m)^ *\|? *:?-{2,}:? *\|', answer)
                and isinstance(ids, list) and len(ids) <= len(steps)
                and all(type(i) is int and 1 <= i <= len(steps) and displayable(steps[i-1]) for i in ids)
                and len(set(ids)) == len(ids) and (not choices or _good_choices(choices, ids, review))):
            answer = answer.strip()
            choices = [c.strip() for c in choices]
            fault = review.check('\n'.join([answer, *choices])) if review else None
            if fault and not usage.get('finish_retry'):
                review.fault, review.draft = fault, answer
                usage['finish_retry'] = True
                return False
            if fault:
                usage['unchecked_figure'] = True
                answer += WARNING
            usage['result_ids'] = ids
            if choices:
                usage['choices'] = choices
            return answer, steps, usage
    if usage.get('finish_retry'):
        usage['finish_failed'] = True
        return 'AI chưa hoàn tất phần trả lời và chọn bảng. Vui lòng thử lại.', steps, usage
    usage['finish_retry'] = True
    return False


def finish_only(number, usage):
    return number > 6 or usage.get('finish_retry', False)


def final_spec(tools, steps):
    """Constrain a forced finish or repair without resending unrelated tool definitions."""
    tool = tools[-1]
    spec = tool.get('function', tool)
    assert spec['name'] == 'finish'
    ids = [i for i, step in enumerate(steps, 1) if displayable(step)]
    description = f"{spec['description']} Valid result_id values: {ids}. Use each at most once. No Markdown grids."
    review = REVIEW.get()
    if review:
        description += review.note()
    updated = dict(spec, description=description)
    return [dict(tool, function=updated) if 'function' in tool else updated]
