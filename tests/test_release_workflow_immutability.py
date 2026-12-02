"""The stable publisher must never replace or delete an existing release/tag."""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_publisher_refuses_existing_draft_or_published_release_without_deletion():
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    publish = workflow.split("  publish:\n", 1)[1]

    guard = (
        'if gh release view "$RELEASE_TAG" >/dev/null 2>&1; then\n'
        '            echo "A draft or published $RELEASE_TAG already exists; refusing to replace or delete existing release assets."\n'
        "            exit 1\n"
        "          fi"
    )
    assert guard in publish
    assert publish.index('if gh release view "$RELEASE_TAG"') < publish.index("gh release create")
    assert "gh release delete" not in workflow
    assert "--method DELETE" not in workflow


def test_publisher_never_retags_an_existing_tag_and_verifies_new_release_before_publish():
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    publish = workflow.split("  publish:\n", 1)[1]

    tag_lookup = 'gh api "repos/$GH_REPO/git/ref/tags/$RELEASE_TAG"'
    tag_identity = 'assert t["type"] == "commit" and t["sha"] == os.environ["RELEASE_COMMIT"]'
    assert tag_lookup in publish
    assert "gh api --method POST" not in publish
    assert tag_identity in publish
    assert publish.index("gh release download") < publish.rindex("sha256sum -c SHA256SUMS")
    assert publish.rindex("sha256sum -c SHA256SUMS") < publish.index("gh release edit")


def test_publisher_requires_explicit_tag_or_manual_opt_in_and_never_runs_on_main_push():
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    publish = workflow.split("  publish:\\n", 1)[1]
    expected = (
        "if: ${{ (github.event_name == 'push' && startsWith(github.ref, 'refs/tags/v')) "
        "|| (github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main' "
        "&& inputs.publish == true) }}"
    )
    assert expected in publish
    assert "publish:\\n        description:" in workflow
    assert "default: false" in workflow
    assert 'test "$GITHUB_REF" = "refs/tags/$RELEASE_TAG"' in publish
    assert "Stable publication requires an explicitly created and pushed version tag." in publish
