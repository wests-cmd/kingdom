"""Admission fence for an owner-configured model profile selected before a wait."""


def require_current_profile(selected, current, *, automatic=False):
    """Do not transfer a prompt to a profile changed after slot selection.

    The caller re-reads the trusted profile store after acquiring the slot.
    This is a configuration revision fence, not a model-host attestation.
    """
    revision = selected.get('updated_at')
    if (revision is None or current.get('updated_at') != revision
            or selected.get('id') != current.get('id') or current.get('disabled')
            or (automatic and not current.get('auto_select', True))):
        raise ValueError('The selected model connection changed or was disabled; review a new request')
    # Defend against revision reuse or a stale/malformed storage record.
    fields = ('provider', 'endpoint', 'model', 'computer_id', 'pool_group', 'max_parallel',
              'hosting', 'auto_select', 'ca_certificate', 'context_characters', 'supports_tools',
              'vision', 'max_output_tokens', 'num_ctx', 'timeout_seconds',
              'tool_choice_mode', 'ollama_think')
    if any(selected.get(key) != current.get(key) for key in fields):
        raise ValueError('The selected model connection changed; review a new request')
