import json
from urllib.request import Request, urlopen
from cryptography.fernet import Fernet
from ai_login import API as OPENROUTER_API

PROFILES = {
    'content': ('Nội dung', 'Soạn caption social bám brief, đúng giọng thương hiệu.'),
    'media': ('Media', 'Đề xuất góc hình, bố cục và chỉ dẫn thiết kế bám brief.'),
    'review': ('Rà soát', 'Kiểm tra brief và bản nháp. Chỉ ra chỗ cần sửa, dữ kiện thiếu và đề xuất chỉnh.'),
}

def cipher(root):
    return Fernet((root / 'ai-encryption.key').read_bytes().strip())

def complete(key, model, profile, context, notes, opener=urlopen, *, provider="openai"):
    data = {
        'model': model,
        'store': False,
        'max_completion_tokens': 1400,
        'messages': [
            {'role': 'system', 'content': PROFILES[profile][1] + ' Trả lời tiếng Việt. Giữ riêng dữ kiện và giả định.'},
            {'role': 'user', 'content': json.dumps({'job': context, 'personal_notes': notes}, ensure_ascii=False)},
        ],
    }
    endpoint = 'https://api.openai.com/v1'
    if provider == 'openrouter':
        endpoint = OPENROUTER_API
        data.pop('store')
        data['max_tokens'] = data.pop('max_completion_tokens')
    request = Request(endpoint + '/chat/completions', data=json.dumps(data).encode(),
                      headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'})
    with opener(request, timeout=25) as response:
        result = json.load(response)
    output = result['choices'][0]['message']['content']
    if not isinstance(output, str) or not output.strip():
        raise ValueError('Empty model response')
    return output[:16000], result.get('usage', {}).get('total_tokens')
