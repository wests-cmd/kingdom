"""Native Ollama chat transport with the harness's OpenAI-shaped contract.

Protocol reference: https://docs.ollama.com/api/chat and Ollama api/types.go.
This converts messages only; it grants no tools or execution authority.
"""
import json
import time
from uuid import uuid4


class NativeChatProtocolError(RuntimeError):
    """Fixed transport diagnostic; never contains generated text or credentials."""


def request_body(profile, request, output_limit):
    choice = request.get('tool_choice')
    if choice not in (None, 'auto', 'none'):
        raise ValueError('Native Ollama does not support required or named tool_choice; select auto or none')
    if request.get('reasoning_effort') is not None:
        raise ValueError('Configure ollama_think on the model profile instead of reasoning_effort for native Ollama')
    messages, names = [], {}
    total_tool_calls = 0
    total_argument_bytes = 0
    for original in request['messages']:
        role = original.get('role')
        if role not in {'system', 'user', 'assistant', 'tool'}:
            raise ValueError('Unsupported native Ollama message role')
        content = original.get('content')
        message = {'role': role, 'content': '' if content is None else content}
        if isinstance(content, list):
            texts, images = [], []
            for part in content:
                if not isinstance(part, dict):
                    raise ValueError('Message content parts must be objects')
                if part.get('type') == 'text' and isinstance(part.get('text'), str):
                    texts.append(part['text'])
                elif part.get('type') == 'image_url':
                    url = part.get('image_url', {}).get('url', '')
                    if not isinstance(url, str) or not url.startswith('data:image/') or ';base64,' not in url:
                        raise ValueError('Native Ollama images require embedded base64 image data')
                    import base64
                    encoded = url.split(';base64,', 1)[1]
                    try:
                        base64.b64decode(encoded, validate=True)
                    except ValueError as error:
                        raise ValueError('Invalid embedded image data') from error
                    images.append(encoded)
                else:
                    raise ValueError('Unsupported native Ollama message content part')
            message['content'] = '\n'.join(texts)
            if images:
                message['images'] = images
        if not isinstance(message['content'], str):
            raise ValueError('Chat content must be text or supported image parts')
        if original.get('reasoning_content') is not None:
            message['thinking'] = original['reasoning_content']
        native_calls = original.get('tool_calls')
        if native_calls is not None:
            if role != 'assistant':
                raise ValueError('Only assistant messages may contain tool calls')
            if not isinstance(native_calls, list):
                raise ValueError('Tool calls must be a list')
            if len(native_calls) > MAX_TOOL_CALLS - total_tool_calls:
                raise ValueError('Tool call history exceeds count limits')
            total_tool_calls += len(native_calls)
            calls = []
            for call in native_calls:
                if not isinstance(call, dict):
                    raise ValueError('Tool calls must be objects')
                function = call.get('function')
                if not isinstance(function, dict):
                    raise ValueError('Tool calls need a function object')
                name = function.get('name')
                if (not isinstance(name, str) or not name or len(name) > MAX_TOOL_NAME_LENGTH
                        or any(ord(character) < 32 for character in name)):
                    raise ValueError('Tool calls need a bounded function name')
                args = function.get('arguments', {})
                if isinstance(args, str):
                    if len(args.encode('utf-8')) > MAX_TOOL_ARGUMENT_BYTES:
                        raise ValueError('Tool argument input exceeds byte limits')
                    try:
                        args = json.loads(args)
                    except (TypeError, ValueError, RecursionError):
                        raise ValueError('Tool arguments must be valid JSON') from None
                encoded = _encode_bounded_tool_arguments(args)
                total_argument_bytes += len(encoded.encode('utf-8'))
                if total_argument_bytes > MAX_TOOL_ARGUMENT_TOTAL_BYTES:
                    raise ValueError('Tool argument history exceeds aggregate byte limits')
                args = json.loads(encoded)
                identifier = call.get('id')
                if (not isinstance(identifier, str) or not identifier
                        or len(identifier) > MAX_TOOL_CALL_ID_LENGTH
                        or any(ord(character) < 32 for character in identifier)
                        or identifier in names):
                    raise ValueError('Tool call IDs must be bounded and unique in the conversation')
                names[identifier] = name
                calls.append({'id': identifier, 'function': {'name': name, 'arguments': args}})
            if calls:
                message['tool_calls'] = calls
        if role == 'tool':
            identifier = original.get('tool_call_id')
            if (not isinstance(identifier, str) or not identifier
                    or len(identifier) > MAX_TOOL_CALL_ID_LENGTH or identifier not in names):
                raise ValueError('Tool result must reference a preceding assistant tool call')
            message.update(tool_call_id=identifier, tool_name=names[identifier])
        messages.append(message)
    options = {'num_predict': output_limit}
    if 'num_ctx' in profile:
        options['num_ctx'] = profile['num_ctx']
    for field in ('temperature', 'top_p'):
        if request.get(field) is not None:
            options[field] = request[field]
    body = {'model': profile['model'], 'messages': messages, 'stream': False, 'options': options}
    output_format=request.get('response_format')
    if output_format is not None:
        if not isinstance(output_format,dict):raise ValueError('Invalid structured output format')
        if output_format.get('type')=='json_object':
            body['format']='json'
        elif output_format.get('type')=='json_schema':
            definition=output_format.get('json_schema')
            schema=definition.get('schema') if isinstance(definition,dict) else None
            if not isinstance(schema,dict) or len(json.dumps(schema).encode())>32768:
                raise ValueError('Structured output schema must be an object up to 32 KiB')
            body['format']=schema
        else:raise ValueError('Unsupported structured output format')
    if request.get('tools') and choice != 'none':
        body['tools'] = request['tools']
    if profile.get('ollama_think') is not None:
        body['think'] = profile['ollama_think']
    return body



MAX_TOOL_ARGUMENT_DEPTH = 64
MAX_TOOL_ARGUMENT_NODES = 10_000
MAX_TOOL_ARGUMENT_BYTES = 262_144
MAX_TOOL_ARGUMENT_TOTAL_BYTES = 1_048_576
MAX_TOOL_CALLS = 32
MAX_TOOL_NAME_LENGTH = 256
MAX_TOOL_CALL_ID_LENGTH = 256


def _encode_bounded_tool_arguments(value):
    """Serialize provider arguments only after bounded, iterative JSON validation."""
    if not isinstance(value, dict):
        raise ValueError('Tool arguments must be a JSON object')
    stack = [(value, 0)]
    seen = set()
    nodes = 0
    input_bytes = 0
    while stack:
        current, depth = stack.pop()
        nodes += 1
        if depth > MAX_TOOL_ARGUMENT_DEPTH or nodes > MAX_TOOL_ARGUMENT_NODES:
            raise ValueError('Tool arguments exceed structural limits')
        if isinstance(current, dict):
            identity = id(current)
            if identity in seen or len(current) > MAX_TOOL_ARGUMENT_NODES - nodes:
                raise ValueError('Tool arguments contain cycles or too many values')
            seen.add(identity)
            for key, child in current.items():
                if not isinstance(key, str) or len(key) > MAX_TOOL_ARGUMENT_BYTES:
                    raise ValueError('Tool argument object keys exceed limits')
                input_bytes += len(key.encode('utf-8'))
                if input_bytes > MAX_TOOL_ARGUMENT_BYTES:
                    raise ValueError('Tool arguments exceed byte limits')
                stack.append((child, depth + 1))
        elif isinstance(current, list):
            identity = id(current)
            if identity in seen or len(current) > MAX_TOOL_ARGUMENT_NODES - nodes:
                raise ValueError('Tool arguments contain cycles or too many values')
            seen.add(identity)
            stack.extend((child, depth + 1) for child in current)
        elif isinstance(current, str):
            if len(current) > MAX_TOOL_ARGUMENT_BYTES:
                raise ValueError('Tool argument strings exceed limits')
            input_bytes += len(current.encode('utf-8'))
            if input_bytes > MAX_TOOL_ARGUMENT_BYTES:
                raise ValueError('Tool arguments exceed byte limits')
        elif current is None or isinstance(current, (bool, int, float)):
            continue
        else:
            raise ValueError('Tool arguments contain a non-JSON value')
    encoded = json.dumps(value, ensure_ascii=False, allow_nan=False)
    if len(encoded.encode('utf-8')) > MAX_TOOL_ARGUMENT_BYTES:
        raise ValueError('Encoded tool arguments exceed byte limits')
    return encoded


def response_payload(profile, payload, request):
    message = payload.get('message')
    if not isinstance(message, dict) or message.get('role') != 'assistant' or payload.get('done') is not True:
        raise NativeChatProtocolError('Native Ollama returned no completed assistant message')
    result = {'role': 'assistant', 'content': message.get('content', '')}
    if not isinstance(result['content'], str):
        raise NativeChatProtocolError('Native Ollama returned invalid assistant text')
    if message.get('thinking'):
        result['reasoning_content'] = message['thinking']
    native_calls = message.get('tool_calls')
    if native_calls is None:
        native_calls = []
    if not isinstance(native_calls, list):
        raise NativeChatProtocolError('Native Ollama returned invalid tool calls')
    if len(native_calls) > MAX_TOOL_CALLS:
        raise NativeChatProtocolError('Native Ollama returned too many tool calls')
    if native_calls and request.get('tool_choice') == 'none':
        raise NativeChatProtocolError('Native Ollama returned tool calls while tool_choice was none')
    if len(native_calls) > 1 and request.get('parallel_tool_calls') is False:
        raise NativeChatProtocolError('Native Ollama returned parallel calls for a single-call request; no calls accepted')
    if native_calls and payload.get('done_reason') == 'length':
        raise NativeChatProtocolError('Native Ollama tool response exhausted its output budget; no calls accepted')
    identifiers = {call.get('id') for m in request['messages'] for call in m.get('tool_calls', [])}
    calls = []
    total_argument_bytes = 0
    for call in native_calls:
        if not isinstance(call, dict):
            raise NativeChatProtocolError('Native Ollama returned invalid tool calls')
        function = call.get('function', {})
        name = function.get('name') if isinstance(function, dict) else None
        if (not isinstance(name, str) or not name or len(name) > MAX_TOOL_NAME_LENGTH
                or any(ord(character) < 32 for character in name)
                or not isinstance(function.get('arguments'), dict)):
            raise NativeChatProtocolError('Native Ollama returned invalid structured tool arguments')
        try:
            arguments = _encode_bounded_tool_arguments(function['arguments'])
            total_argument_bytes += len(arguments.encode('utf-8'))
            if total_argument_bytes > MAX_TOOL_ARGUMENT_TOTAL_BYTES:
                raise ValueError('Tool argument batch exceeds byte limits')
        except (TypeError, ValueError, OverflowError, RecursionError):
            raise NativeChatProtocolError('Native Ollama returned invalid structured tool arguments') from None
        identifier = call.get('id') or 'call_' + uuid4().hex
        if (not isinstance(identifier, str) or not identifier
                or len(identifier) > MAX_TOOL_CALL_ID_LENGTH
                or any(ord(character) < 32 for character in identifier)
                or identifier in identifiers):
            raise NativeChatProtocolError('Native Ollama returned duplicate or invalid tool call IDs')
        identifiers.add(identifier)
        calls.append({'id': identifier, 'type': 'function', 'function': {
            'name': name, 'arguments': arguments}})
    if calls:
        result['tool_calls'] = calls
    prompt_tokens, completion_tokens = payload.get('prompt_eval_count', 0), payload.get('eval_count', 0)
    return {'id': 'chatcmpl-' + uuid4().hex, 'object': 'chat.completion', 'created': int(time.time()),
            'model': payload.get('model', profile['model']), 'choices': [{'index': 0, 'message': result,
                'finish_reason': 'tool_calls' if calls else ('length' if payload.get('done_reason') == 'length' else 'stop')}],
            'usage': {'prompt_tokens': prompt_tokens, 'completion_tokens': completion_tokens,
                      'total_tokens': prompt_tokens + completion_tokens}}
