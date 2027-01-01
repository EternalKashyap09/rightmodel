from ml.report import build


def test_documents_agree_with_the_result_files() -> None:
    """If this fails, run `uv run python -m ml.report`."""
    for path, text in build().items():
        assert path.read_text(encoding="utf-8") == text, f"{path} is out of date"
