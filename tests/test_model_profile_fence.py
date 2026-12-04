import pytest
from backend.models.profile_fence import require_current_profile


@pytest.fixture
def selected():
    return {'id': 'model', 'updated_at': 1.0, 'provider': 'ollama',
            'endpoint': 'http://127.0.0.1:11434', 'model': 'installed',
            'max_parallel': 1, 'auto_select': True}


def test_unchanged_profile_may_use_slot_without_comparing_credentials(selected):
    require_current_profile(selected, {**selected, 'api_key': 'fixture'}, automatic=True)


@pytest.mark.parametrize('change', [
    {'updated_at': 2.0}, {'updated_at': None}, {'id': 'other'},
    {'endpoint': 'https://different.example'}, {'computer_id': 'another'},
    {'model': 'replacement'}, {'max_parallel': 4}, {'disabled': True},
    {'vision': False}, {'auto_select': False},
])
def test_changed_automatic_profile_refused(selected, change):
    with pytest.raises(ValueError, match='changed'):
        require_current_profile(selected, {**selected, **change}, automatic=True)


def test_explicit_trial_profile_still_allowed(selected):
    trial = {**selected, 'auto_select': False}
    require_current_profile(trial, trial)


def test_missing_revision_is_not_a_valid_fence(selected):
    record = dict(selected)
    del record['updated_at']
    with pytest.raises(ValueError, match='changed'):
        require_current_profile(record, record)
