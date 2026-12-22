import json

import pytest

from waldofinder.cli import execute, parser
from waldofinder.provider import DECISION_MODEL
from waldofinder.raster import Raster


@pytest.mark.parametrize("options", [["--strategy", "bbox"], ["--reasoning-effort", "high"]])
def test_cli_rejects_unsupported_decision_controls_before_provider(tmp_path, monkeypatch, options):
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-cli-validation")
    image = tmp_path / "scene.png"
    Raster.blank((17, 11)).save(image)
    monkeypatch.setattr(
        "waldofinder.cli.public_models", lambda: {DECISION_MODEL: {"id": DECISION_MODEL}}
    )

    def provider(_):
        pytest.fail("Unsupported settings must fail before provider creation")

    monkeypatch.setattr("waldofinder.cli.OpenRouter", provider)
    args = parser().parse_args(["run", str(image), "--model", DECISION_MODEL, *options])
    with pytest.raises(ValueError, match="supports grid|reasoning effort"):
        execute(args)


def test_cli_lists_decisions_as_typed_output(monkeypatch, capsys):
    monkeypatch.setattr(
        "waldofinder.cli.public_models", lambda: {DECISION_MODEL: {"id": DECISION_MODEL}}
    )
    assert execute(parser().parse_args(["models"])) == 0
    assert f"{DECISION_MODEL}\tstructured=True" in capsys.readouterr().out


def test_offline_preview_and_refuse_overwrite(tmp_path):
    image = tmp_path / "test.png"
    Raster.blank((17, 11)).save(image)
    output = tmp_path / "preview"
    args = parser().parse_args(["preview", str(image), "--tiles", "7", "--output", str(output)])
    assert execute(args) == 0
    assert len(json.loads((output / "regions.json").read_text())) == 7
    import pytest

    with pytest.raises(FileExistsError):
        execute(args)


def test_cli_exposes_reasoning_effort():
    args = parser().parse_args(
        [
            "run",
            "scene.png",
            "--model",
            "test",
            "--reasoning-effort",
            "high",
            "--max-tokens",
            "8192",
        ]
    )
    assert args.reasoning_effort == "high" and args.max_tokens == 8192


def test_direct_box_preview_exports_one_full_resolution_image(tmp_path):
    scene = tmp_path / "scene.png"
    Raster.blank((17, 11), "white").save(scene)
    output = tmp_path / "direct-preview"
    args = parser().parse_args(
        ["preview", str(scene), "--strategy", "bbox", "--tiles", "200", "--output", str(output)]
    )
    assert execute(args) == 0
    rows = json.loads((output / "regions.json").read_text())
    assert len(rows) == 1 and rows[0]["crop_box"] == [0, 0, 17, 11]
    assert Raster.open(output / "crops/root.jpg").size == (17, 11)
