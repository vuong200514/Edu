"""Keep public activity summaries separate from private tool arguments and results."""

import json
import re
import unicodedata
from copy import deepcopy


_FIELD_DESCRIPTION = (
    'Một câu tiếng Việt ngắn, dễ hiểu về việc đang làm và mục đích. Bắt đầu bằng động từ, không xưng hô, không viết “Mình đang”. Không SQL, tên công cụ, '
    'schema, JSON, tên riêng, ID, số liệu, thông tin riêng tư hay suy luận.'
)
GUIDANCE = (
    'Trong mỗi lượt JSON, kể cả finish, viết trường tiến trình progress đầu tiên nếu có. '
    f'{_FIELD_DESCRIPTION} Tối đa 140 ký tự. Chỉ viết hoa đầu câu, không dùng chữ số hay tên '
    'bảng, cột. Ví dụ “Đối chiếu điểm để tìm những môn cần cải thiện.”'
)
_OLD_EXPLANATION = 'First, one brief Vietnamese action with scope and criterion. No SQL or private reasoning.'


def with_updates(tool_specs):
    """Extend only the schema seen by the model, preserving any business field named progress."""
    tools = []
    for spec in tool_specs:
        tool = deepcopy(spec)
        tools.append(tool)
        schema = tool['inputSchema']
        fields = schema.get('properties', {})
        if 'progress' in fields:
            continue
        explanation = fields.get('explanation')
        if (tool['name'] == 'query_data' and isinstance(explanation, dict)
                and explanation.get('description') == _OLD_EXPLANATION):
            explanation['description'] = 'Tiêu đề bảng ngắn bằng tiếng Việt, nêu phạm vi và tiêu chí.'
        label = {'type': 'string', 'description': _FIELD_DESCRIPTION, 'minLength': 1, 'maxLength': 140}
        schema['properties'] = {'progress': label, **fields}
        schema['required'] = ['progress', *(k for k in schema.get('required', []) if k != 'progress')]
    return tools


_ACTION = re.compile(
    r'^(?:(?:mình|tôi|em|chúng tôi) )?(?:đang )?'
    r'(?:kiểm tra|kiểm chứng|đối chiếu|tổng hợp|tìm|tra|xem|đọc|so sánh|thống kê|tính|rà|'
    r'xác minh|xác định|chuẩn bị|phân tích|tập hợp|tổng kết|sắp xếp|lấy|đếm|gom|thu thập|'
    r'làm rõ|tóm tắt|xử lý|lọc|phân loại|phân nhóm|chọn|soạn|ghép|kết nối|'
    r'khảo sát|đánh giá|lập|tạo|ước tính|hoàn thiện|đánh dấu|cập nhật) '
)
# Allow common school subjects in context, but no arbitrary capitals or initials in the text.
_SUBJECT = re.compile(
    r'\b(môn|điểm) (Toán|Ngữ văn|Văn|Tiếng Anh|Tiếng Việt|Vật lý|Vật lí|Hóa học|'
    r'Sinh học|Lịch sử|Địa lý|Địa lí|Tin học|Công nghệ)\b'
)
_UNSAFE = re.compile(
    r'\b(?:sql|select|from|where|join|insert|update|delete|drop|table|column|query|schema|json|'
    r'api|mcp|tool|finish|progress|explanation|prompt|token|secret|key|password|id|ten|url|'
    r'http|https|www|data|orders|users|student|order|count|sum|limit|debug|model|llm|'
    r'mã|định danh|họ tên|địa chỉ|điện thoại|email|mật khẩu|bí mật|riêng tư|căn cước|ngày sinh|'
    r'truy vấn|câu lệnh|tên bảng|tên cột|cột|khóa truy cập|suy luận|suy nghĩ|tôi nghĩ|mình nghĩ|'
    r'bảng (?!điểm\b|kết quả\b|tổng hợp\b|thống kê\b|so sánh\b)|'
    r'giả sử|phỏng đoán|vì|do đó|nên|nguyễn|trần|lê|hoàng|phan|vũ|bùi|đặng|trịnh|'
    r'phạm(?! vi\b)|nguyen|tran|huỳnh|đinh|hồ(?! sơ\b)|thị (?!trường\b)|'
    r'(?:học sinh|giáo viên|bạn|của|em) (?:an|bình|nam|minh|linh|mai|lan|anh|hoa|hùng|hà|trang))\b'
)
# A label consists only of Vietnamese words, commas between phrases and an optional full stop.
_WORD = r'[a-eghik-vxyàáâãèéêìíòóôõùúýăđĩũơưạ-ỹ]{1,7}'
_PROSE = re.compile(rf'{_WORD}(?:,? {_WORD})*')


# The step list names the work only. Drop a pronoun the model adds anyway.
_LEAD = re.compile(r'^(?:(?:mình|tôi|em|chúng tôi) (?:đang )?|đang )', re.I)


def clean(value):
    """Accept one public Vietnamese action. Reject the whole label on any unsafe suffix."""
    if not isinstance(value, str) or len(value) > 1024:
        return ''
    text = ' '.join(unicodedata.normalize('NFC', value).split())
    if not 1 <= len(text) <= 140 or text.isascii():
        return ''
    body = text[:1].lower() + text[1:].removesuffix('.')
    body = _SUBJECT.sub(lambda match: match[0].lower(), body)
    if not _PROSE.fullmatch(body) or not _ACTION.match(body) or _UNSAFE.search(body):
        return ''
    text = _LEAD.sub('', text)
    return text[:1].upper() + text[1:]


_FIRST_FIELD = re.compile(r'^\s*\{\s*"progress"\s*:\s*(?=")')


def intent(fragment):
    """Read a complete first label while the rest of the tool arguments are still streaming."""
    if not isinstance(fragment, str):
        return None
    prefix = fragment[:1024]  # A 140-character label may use JSON Unicode escapes.
    match = _FIRST_FIELD.match(prefix)
    if not match:
        return None
    try:
        value, end = json.JSONDecoder().raw_decode(prefix, match.end())
    except ValueError:
        return None
    if not re.match(r'\s*(?:[,}]|$)', prefix[end:]):
        return None
    label = clean(value)
    if label:
        return dict(step_id='model', label=label, status='running')


def title(tool, args):
    return clean(args.get('progress')) if isinstance(args, dict) else ''


def outcome(tool, args, response, elapsed):
    err = response.get('error') or {}
    source = (response.get('result') or {}).get('structuredContent') or {}
    state = 'done'
    if err:
        info = err.get('data') or {}
        rule = (info.get('details') or {}).get('rule')
        state = 'error'
        if rule == 'NO_SELECT_STAR':
            detail = 'Đã chặn trước khi chạy. Cần liệt kê từng cột thay vì chọn tất cả bằng dấu *.'
        elif info.get('http_status') in (401, 403):
            detail = 'Tài khoản chưa có quyền thực hiện yêu cầu này.'
            state = 'blocked'
        elif info.get('blocked_stage') == 'STEP_2_AST_FIREWALL':
            detail = 'Câu truy vấn không hợp lệ. Chưa chạy trên dữ liệu.'
        else:
            detail = 'Tra cứu gặp lỗi. Chưa có kết quả để kết luận.'
    elif source.get('status') == 'ACCESS_DENIED':
        state = 'blocked'
        detail = 'Bộ lọc vượt phạm vi được cấp. Chưa thể kết luận dữ liệu trống.'
    elif tool == 'describe_data':
        n, k = len(source.get('tables', {})), len(source.get('definitions', {}))
        parts = ([f'{n} nguồn'] if n else []) + ([f'{k} quy ước'] if k else [])
        detail = 'Đã đọc ' + ' và '.join(parts) if parts else 'Không có mô tả nào trong phạm vi được xem'
    elif tool == 'search_documents':
        n = len(source.get('hits', []))
        detail = f'Tìm thấy {n} đoạn tài liệu' if n else 'Không tìm thấy đoạn tài liệu phù hợp'
    elif tool == 'query_data':
        n = source.get('row_count', 0)
        detail = f'Trả về {n} dòng' if n else 'Không có dòng nào khớp trong phạm vi được xem'
    else:
        detail = ''
    return dict(label=title(tool, args), detail=detail, status=state, ms=elapsed)
