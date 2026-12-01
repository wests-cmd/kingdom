import pytest

from scripts.release_artifacts import validate_channel


@pytest.mark.parametrize("channel", ["development", "preview", "stable"])
def test_release_artifact_channel_accepts_only_the_three_product_channels(channel):
    assert validate_channel(channel) == channel


@pytest.mark.parametrize("channel", ["unknown", "prerelease", "", None, "stable;publish"])
def test_release_artifact_channel_rejects_unrecognized_values(channel):
    with pytest.raises(ValueError, match="Release channel"):
        validate_channel(channel)
