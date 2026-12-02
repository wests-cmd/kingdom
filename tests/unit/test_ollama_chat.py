import json
import pytest
from backend.models.ollama_chat import (request_body, response_payload, NativeChatProtocolError,
    MAX_TOOL_ARGUMENT_BYTES, MAX_TOOL_ARGUMENT_TOTAL_BYTES, MAX_TOOL_ARGUMENT_DEPTH, MAX_TOOL_CALLS)


PROFILE = {'model': 'configured', 'num_ctx': 4096, 'ollama_think': False}


@pytest.mark.parametrize('call', [None, 17, [], {'function': None}, {'function': []}])
def test_malformed_provider_calls_fail_with_safe_protocol_diagnostic(call):
    payload = response()
    payload['message']['tool_calls'] = [call]
    with pytest.raises(NativeChatProtocolError, match='invalid'):
        response_payload(PROFILE, payload, request())


@pytest.mark.parametrize('value', [float('nan'), float('inf'), float('-inf')])
def test_nonfinite_provider_arguments_cannot_become_executable_json(value):
    payload = response()
    payload['message']['tool_calls'][0]['function']['arguments'] = {'nested': [value]}
    with pytest.raises(NativeChatProtocolError, match='invalid'):
        response_payload(PROFILE, payload, request())


def test_deeply_nested_provider_arguments_fail_with_safe_protocol_diagnostic():
    payload = response()
    nested = {}
    current = nested
    for _ in range(2000):
        child = {}
        current['next'] = child
        current = child
    payload['message']['tool_calls'][0]['function']['arguments'] = nested
    with pytest.raises(NativeChatProtocolError, match='invalid'):
        response_payload(PROFILE, payload, request())


def test_tool_arguments_accept_depth_at_the_documented_limit():
    payload = response()
    nested = {}
    current = nested
    for _ in range(64):
        child = {}
        current['next'] = child
        current = child
    payload['message']['tool_calls'][0]['function']['arguments'] = nested
    adapted = response_payload(PROFILE, payload, request())
    assert json.loads(adapted['choices'][0]['message']['tool_calls'][0]['function']['arguments']) == nested


def test_tool_arguments_reject_unbounded_node_count():
    payload = response()
    payload['message']['tool_calls'][0]['function']['arguments'] = {'values': list(range(10_001))}
    with pytest.raises(NativeChatProtocolError, match='invalid'):
        response_payload(PROFILE, payload, request())


@pytest.mark.parametrize('value', [False, 0, '', {}])
def test_falsey_non_list_calls_are_not_silently_treated_as_empty(value):
    payload = response()
    payload['message']['tool_calls'] = value
    with pytest.raises(NativeChatProtocolError, match='invalid'):
        response_payload(PROFILE, payload, request())


def test_structured_output_schema_is_transported_without_granting_tools():
    schema={'type':'object','properties':{'steps':{'type':'array','items':{'enum':['normalize_line_endings','text_digest']}}},'required':['steps']}
    body=request_body(PROFILE,{'messages':[{'role':'user','content':'Design a workflow'}],
        'response_format':{'type':'json_schema','json_schema':{'name':'workflow','schema':schema}}},256)
    assert body['format']==schema and 'tools' not in body
    assert body['options']['num_predict']==256


@pytest.mark.parametrize('value',[{},'json',{'type':'xml'},{'type':'json_schema','json_schema':{'schema':[]}},
    {'type':'json_schema','json_schema':{'schema':{'description':'x'*32768}}}])
def test_invalid_or_unbounded_structured_formats_are_rejected(value):
    with pytest.raises(ValueError):request_body(PROFILE,{'messages':[{'role':'user','content':'data'}],'response_format':value},128)


def test_json_object_mode_preserves_profile_thinking_configuration():
    body=request_body(PROFILE,{'messages':[{'role':'user','content':'data'}],'response_format':{'type':'json_object'}},128)
    assert body['format']=='json' and body['think'] is False


def request():
    return {'messages': [{'role': 'user', 'content': 'Read the project'}],
            'tools': [{'type': 'function', 'function': {'name': 'read_file', 'parameters': {'type': 'object'}}}],
            'tool_choice': 'auto', 'parallel_tool_calls': False, 'temperature': 0.2}


def response(**kwargs):
    return {'message': {'role': 'assistant', 'content': '', 'tool_calls': [
        {'function': {'name': 'read_file', 'arguments': {'path': 'note.txt'}}}]},
            'done': True, 'done_reason': 'stop', 'prompt_eval_count': 10, 'eval_count': 4, **kwargs}


def test_native_options_and_structured_tool_roundtrip_preserve_linkage():
    initial = request()
    native = request_body(PROFILE, initial, 128)
    assert native['options'] == {'num_predict': 128, 'num_ctx': 4096, 'temperature': 0.2}
    assert native['think'] is False and native['stream'] is False
    adapted = response_payload(PROFILE, response(), initial)
    assert adapted['usage'] == {'prompt_tokens': 10, 'completion_tokens': 4, 'total_tokens': 14}
    assistant = adapted['choices'][0]['message']
    call = assistant['tool_calls'][0]
    assert call['id'] and json.loads(call['function']['arguments']) == {'path': 'note.txt'}
    initial['messages'] += [assistant, {'role': 'tool', 'tool_call_id': call['id'], 'content': '{"text":"checked"}'}]
    followup = request_body(PROFILE, initial, 128)
    assert followup['messages'][-2]['tool_calls'][0]['id'] == call['id']
    assert followup['messages'][-2]['tool_calls'][0]['function']['arguments'] == {'path': 'note.txt'}
    assert followup['messages'][-1]['tool_name'] == 'read_file'
    assert followup['messages'][-1]['tool_call_id'] == call['id']


def test_thinking_default_is_not_silently_changed_and_text_limit_reported():
    native = request_body({'model': 'plain'}, request(), 64)
    assert 'think' not in native and 'num_ctx' not in native['options']
    adapted = response_payload(PROFILE, response(message={'role': 'assistant', 'content': 'partial', 'thinking': 'private reasoning'}, done_reason='length'), request())
    assert adapted['choices'][0]['finish_reason'] == 'length'
    assert adapted['choices'][0]['message']['reasoning_content'] == 'private reasoning'


@pytest.mark.parametrize('kwargs', [{'tool_choice': 'required'}, {'tool_choice': {'type': 'function', 'function': {'name': 'read_file'}}}, {'reasoning_effort': 'high'}])
def test_unsupported_controls_fail_instead_of_being_ignored(kwargs):
    with pytest.raises(ValueError): request_body(PROFILE, {**request(), **kwargs}, 64)


def test_unlinked_tool_result_and_nonobject_arguments_rejected():
    with pytest.raises(ValueError, match='preceding'):
        request_body(PROFILE, {'messages': [{'role': 'tool', 'tool_call_id': 'unknown', 'content': 'fake'}]}, 64)
    history = {'messages': [{'role': 'assistant', 'content': '', 'tool_calls': [
        {'id': 'call1', 'function': {'name': 'read_file', 'arguments': '[]'}}]}]}
    with pytest.raises(ValueError): request_body(PROFILE, history, 64)


def test_incomplete_parallel_or_budget_truncated_calls_are_not_executable():
    with pytest.raises(RuntimeError): response_payload(PROFILE, response(done=False), request())
    with pytest.raises(RuntimeError, match='budget'): response_payload(PROFILE, response(done_reason='length'), request())
    payload = response(); payload['message']['tool_calls'] *= 2
    with pytest.raises(RuntimeError, match='parallel'): response_payload(PROFILE, payload, request())


def test_tool_choice_none_removes_offered_tools_and_rejects_calls():
    body = {**request(), 'tool_choice': 'none'}
    assert 'tools' not in request_body(PROFILE, body, 64)
    with pytest.raises(RuntimeError): response_payload(PROFILE, response(), body)


def test_tool_arguments_reject_single_value_over_byte_limit():
    payload = response()
    payload['message']['tool_calls'][0]['function']['arguments'] = {
        'payload': 'x' * (MAX_TOOL_ARGUMENT_BYTES + 1)}
    with pytest.raises(NativeChatProtocolError, match='invalid'):
        response_payload(PROFILE, payload, request())


def test_tool_arguments_reject_json_escape_expansion_over_byte_limit():
    payload = response()
    payload['message']['tool_calls'][0]['function']['arguments'] = {
        'payload': '\x00' * 50_000}
    with pytest.raises(NativeChatProtocolError, match='invalid'):
        response_payload(PROFILE, payload, request())


def test_tool_arguments_reject_aggregate_bytes_across_calls():
    payload = response()
    payload['message']['tool_calls'] = [
        {'id': f'call-{index}', 'function': {
            'name': 'run', 'arguments': {'payload': 'x' * (MAX_TOOL_ARGUMENT_TOTAL_BYTES // 5)}}}
        for index in range(5)
    ]
    call_request = request()
    call_request['parallel_tool_calls'] = True
    with pytest.raises(NativeChatProtocolError, match='invalid'):
        response_payload(PROFILE, payload, call_request)


def test_native_tool_call_count_is_bounded():
    payload = response()
    payload['message']['tool_calls'] = [
        {'id': f'call-{index}', 'function': {
            'name': 'run', 'arguments': {}}}
        for index in range(MAX_TOOL_CALLS + 1)
    ]
    call_request = request()
    call_request['parallel_tool_calls'] = True
    with pytest.raises(NativeChatProtocolError, match='too many'):
        response_payload(PROFILE, payload, call_request)


@pytest.mark.parametrize('field,value', [
    ('name', 'n' * 257),
    ('id', 'i' * 257),
])
def test_native_tool_names_and_ids_have_bounded_lengths(field, value):
    payload = response()
    call = payload['message']['tool_calls'][0]
    if field == 'name':
        call['function']['name'] = value
    else:
        call['id'] = value
    with pytest.raises(NativeChatProtocolError, match='invalid'):
        response_payload(PROFILE, payload, request())

@pytest.mark.parametrize('value', ['', 0, False, {}])
def test_request_history_rejects_falsey_non_list_tool_calls(value):
    body = request()
    body['messages'] = [{'role': 'assistant', 'content': '', 'tool_calls': value}]
    with pytest.raises(ValueError, match='list'):
        request_body(PROFILE, body, 64)


def test_request_history_bounds_tool_call_count_across_messages():
    body = request()
    body['messages'] = [{'role': 'assistant', 'content': '', 'tool_calls': [
        {'id': f'call-{index}', 'function': {'name': 'read_file', 'arguments': {}}}
        for index in range(MAX_TOOL_CALLS + 1)
    ]}]
    with pytest.raises(ValueError, match='count limits'):
        request_body(PROFILE, body, 64)


def test_request_history_bounds_aggregate_argument_bytes():
    body = request()
    body['messages'] = [{'role': 'assistant', 'content': '', 'tool_calls': [
        {'id': f'call-{index}', 'function': {
            'name': 'read_file', 'arguments': {'payload': 'x' * 220_000}}}
        for index in range(5)
    ]}]
    with pytest.raises(ValueError, match='aggregate byte limits'):
        request_body(PROFILE, body, 64)


@pytest.mark.parametrize('arguments', [
    {'nested': float('nan')},
    {'nested': float('inf')},
    {'nested': {'value': 'x' * (MAX_TOOL_ARGUMENT_BYTES + 1)}},
])
def test_request_history_rejects_nonfinite_or_oversized_arguments(arguments):
    body = request()
    body['messages'] = [{'role': 'assistant', 'content': '', 'tool_calls': [
        {'id': 'call-1', 'function': {'name': 'read_file', 'arguments': arguments}}
    ]}]
    with pytest.raises(ValueError):
        request_body(PROFILE, body, 64)


def test_request_history_rejects_deep_arguments_and_oversized_identifiers():
    nested = {}
    current = nested
    for _ in range(MAX_TOOL_ARGUMENT_DEPTH + 1):
        child = {}
        current['next'] = child
        current = child
    body = request()
    body['messages'] = [{'role': 'assistant', 'content': '', 'tool_calls': [
        {'id': 'call-1', 'function': {'name': 'read_file', 'arguments': nested}}
    ]}]
    with pytest.raises(ValueError, match='structural limits'):
        request_body(PROFILE, body, 64)

    for field, value in [('name', 'n' * 257), ('id', 'i' * 257)]:
        call = {'id': 'call-1', 'function': {'name': 'read_file', 'arguments': {}}}
        if field == 'name':
            call['function']['name'] = value
        else:
            call['id'] = value
        body['messages'] = [{'role': 'assistant', 'content': '', 'tool_calls': [call]}]
        with pytest.raises(ValueError):
            request_body(PROFILE, body, 64)

def test_request_history_rejects_oversized_json_argument_text_before_parsing():
    body = request()
    raw = '{"payload":"' + ('x' * (MAX_TOOL_ARGUMENT_BYTES + 1)) + '"}'
    body['messages'] = [{'role': 'assistant', 'content': '', 'tool_calls': [
        {'id': 'call-1', 'function': {'name': 'read_file', 'arguments': raw}}
    ]}]
    with pytest.raises(ValueError, match='input exceeds byte limits'):
        request_body(PROFILE, body, 64)

def test_request_history_rejects_tool_calls_on_non_assistant_messages():
    body = request()
    body['messages'] = [{'role': 'user', 'content': 'Do this', 'tool_calls': [
        {'id': 'call-1', 'function': {'name': 'read_file', 'arguments': {}}}
    ]}]
    with pytest.raises(ValueError, match='assistant messages'):
        request_body(PROFILE, body, 64)
