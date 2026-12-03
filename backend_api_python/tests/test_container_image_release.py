from __future__ import annotations

import re
from pathlib import Path


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
BACKEND_IMAGE = "ghcr.io/zhaozhenxiong/kcpq-backend"
FRONTEND_IMAGE = "ghcr.io/zhaozhenxiong/kcpq-frontend"
MOBILE_IMAGE = "ghcr.io/zhaozhenxiong/kcpq-mobile"
LEGACY_BACKEND_IMAGE = "ghcr.io/openbyteinc/quantdinger-backend"
LEGACY_FRONTEND_IMAGE = "ghcr.io/openbyteinc/quantdinger-frontend"
LEGACY_MOBILE_IMAGE = "ghcr.io/openbyteinc/quantdinger-mobile"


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

def test_frontend_and_mobile_root_workflows_publish_signed_multiarch_images():
    expected = {
        "frontend-publish.yml": ("frontend", "kcpq-frontend", "QuantDinger-Vue"),
        "mobile-publish.yml": ("mobile", "kcpq-mobile", "QuantDinger-Mobile"),
    }
    for filename, (job, repository, context) in expected.items():
        workflow = (REPOSITORY_ROOT / ".github/workflows" / filename).read_text(encoding="utf-8")
        assert f"IMAGE_REPOSITORY: {repository}" in workflow
        assert f"context: ./{context}" in workflow
        assert f"file: ./{context}/Dockerfile" in workflow
        assert "platforms: linux/amd64,linux/arm64" in workflow
        assert "packages: write" in workflow
        assert "id-token: write" in workflow
        assert "provenance: mode=max" in workflow
        assert "sbom: true" in workflow
        assert "cosign sign --yes" in workflow
        assert f"image: ${{{{ steps.image.outputs.name }}}}" in workflow
        assert f"${{{{ needs.{job}.outputs.image }}}}" in workflow
        assert "${{ github.repository }}" in workflow
        assert (
            f"/\\.github/workflows/{filename.removesuffix('.yml')}\\.yml@refs/tags/v"
            in workflow
        )
        for action in re.findall(r"uses:\s+([^\s]+)", workflow):
            assert re.search(r"@[0-9a-f]{40}(?:\s|$)", action), action


def test_frontend_and_mobile_release_assets_have_unique_names_and_checksums():
    assets = []
    for filename, prefix in (
        ("frontend-publish.yml", "kcpq-frontend"),
        ("mobile-publish.yml", "kcpq-mobile"),
    ):
        workflow = (REPOSITORY_ROOT / ".github/workflows" / filename).read_text(encoding="utf-8")
        archive = f"{prefix}-dist.tar.gz"
        assert f"tar -czf {archive}" in workflow
        assert f"sha256sum {archive} | tee {archive}.sha256" in workflow
        assets.extend((archive, f"{archive}.sha256"))
    assert len(assets) == len(set(assets)) == 4


def test_all_image_consumers_use_kcpq_packages():
    env_template = (REPOSITORY_ROOT / ".env.example").read_text(encoding="utf-8")
    for compose_name in ("docker-compose.ghcr.yml", "docker-compose.yml"):
        compose = (REPOSITORY_ROOT / compose_name).read_text(encoding="utf-8")
        backend_defaults = re.findall(r"\$\{BACKEND_IMAGE:-([^}]+)\}", compose)
        if compose_name == "docker-compose.ghcr.yml":
            assert set(backend_defaults) == {BACKEND_IMAGE}
        else:
            assert "${BACKEND_IMAGE:-" not in compose
        assert re.findall(r"\$\{FRONTEND_IMAGE:-([^}]+)\}", compose) == [FRONTEND_IMAGE]
        assert re.findall(r"\$\{MOBILE_IMAGE:-([^}]+)\}", compose) == [MOBILE_IMAGE]
        assert LEGACY_BACKEND_IMAGE not in compose
        assert LEGACY_FRONTEND_IMAGE not in compose
        assert LEGACY_MOBILE_IMAGE not in compose

    for variable, image in (
        ("BACKEND_IMAGE", BACKEND_IMAGE),
        ("FRONTEND_IMAGE", FRONTEND_IMAGE),
        ("MOBILE_IMAGE", MOBILE_IMAGE),
    ):
        assert f"# {variable}={image}" in env_template

    for relative in (
        "docs/deployment/CLOUD_DEPLOYMENT_EN.md",
        "docs/deployment/CLOUD_DEPLOYMENT_CN.md",
    ):
        deployment_guide = (REPOSITORY_ROOT / relative).read_text(encoding="utf-8")
        for image in (BACKEND_IMAGE, FRONTEND_IMAGE, MOBILE_IMAGE):
            assert f"docker pull {image}:latest" in deployment_guide
        assert LEGACY_BACKEND_IMAGE not in deployment_guide
        assert LEGACY_FRONTEND_IMAGE not in deployment_guide
        assert LEGACY_MOBILE_IMAGE not in deployment_guide
