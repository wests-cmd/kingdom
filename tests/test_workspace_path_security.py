import pytest

from backend.runtime.computer_tools import workspace_path


def test_workspace_paths_are_bounded_relative_and_normalized(tmp_path, monkeypatch):
    root = tmp_path / 'workspace'
    monkeypatch.setenv('KINGDOM_WORKSPACE', str(root))
    assert workspace_path('projects/build.txt') == root / 'projects' / 'build.txt'
    assert workspace_path('.') == root
    for name in ('../escape', 'projects/../../escape', 'C:/Windows/system.ini',
                 r'\\server\share\payload', 'bad\x00name', 'folder/file:stream',
                 'folder/name. ', 'x' * 4097):
        with pytest.raises(ValueError):
            workspace_path(name)


def test_workspace_path_rejects_symlink_escape(tmp_path, monkeypatch):
    root = tmp_path / 'workspace'
    outside = tmp_path / 'outside'
    root.mkdir()
    outside.mkdir()
    try:
        (root / 'escape').symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip('Directory symlinks are unavailable on this platform')
    monkeypatch.setenv('KINGDOM_WORKSPACE', str(root))
    with pytest.raises(ValueError, match='escapes'):
        workspace_path('escape/secret.txt', create_root=False)
