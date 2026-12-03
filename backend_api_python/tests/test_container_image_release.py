from __future__ import annotations

import re
from pathlib import Path


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
BACKEND_IMAGE = "ghcr.io/zhaozhenxiong/kcpq-backend"
LEGACY_BACKEND_IMAGE = "ghcr.io/openbyteinc/quantdinger-backend"


def test_backend_image_workflow_uses_current_repository_namespace():
    workflow = (REPOSITORY_ROOT / ".github/workflows/docker-publish.yml").read_text(
        encoding="utf-8"
    )

    assert "IMAGE_REPOSITORY: kcpq-backend" in workflow
    assert (
        'run: echo "name=ghcr.io/${GITHUB_REPOSITORY_OWNER,,}/${IMAGE_REPOSITORY}"'
        in workflow
    )
    assert "images: ${{ steps.image.outputs.name }}" in workflow
    assert "IMAGE_NAME: ${{ steps.image.outputs.name }}" in workflow
    assert LEGACY_BACKEND_IMAGE not in workflow


def test_release_cosign_identity_uses_current_repository():
    workflow = (REPOSITORY_ROOT / ".github/workflows/docker-publish.yml").read_text(
        encoding="utf-8"
    )

    assert "image: ${{ steps.image.outputs.name }}" in workflow
    assert workflow.count("${{ needs.backend.outputs.image }}") == 2
    assert "${{ github.repository }}" in workflow
    assert "OpenByteInc/QuantDinger/.github/workflows/docker-publish.yml" not in workflow


def test_backend_image_consumers_use_kcpq_package():
    compose = (REPOSITORY_ROOT / "docker-compose.ghcr.yml").read_text(encoding="utf-8")
    backend_defaults = re.findall(r"\$\{BACKEND_IMAGE:-([^}]+)\}", compose)
    env_template = (REPOSITORY_ROOT / ".env.example").read_text(encoding="utf-8")

    assert len(backend_defaults) == 12
    assert set(backend_defaults) == {BACKEND_IMAGE}
    assert f"# BACKEND_IMAGE={BACKEND_IMAGE}" in env_template

    for relative in (
        "docs/deployment/CLOUD_DEPLOYMENT_EN.md",
        "docs/deployment/CLOUD_DEPLOYMENT_CN.md",
    ):
        deployment_guide = (REPOSITORY_ROOT / relative).read_text(encoding="utf-8")
        assert f"docker pull {BACKEND_IMAGE}:latest" in deployment_guide
        assert LEGACY_BACKEND_IMAGE not in deployment_guide
