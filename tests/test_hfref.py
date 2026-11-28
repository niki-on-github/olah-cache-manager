import pytest

from manager.hfref import parse_ref, valid_file_path
from manager.jobs import select_files


@pytest.mark.parametrize("text,expected", [
    ("org/repo", ("models", "org", "repo", None, None)),
    ("datasets/org/repo", ("datasets", "org", "repo", None, None)),
    ("https://huggingface.co/org/repo", ("models", "org", "repo", None, None)),
    ("hf.co/org/repo", ("models", "org", "repo", None, None)),
    ("https://huggingface.co/org/repo/tree/dev/sub", ("models", "org", "repo", "dev", None)),
    ("https://huggingface.co/org/repo/blob/main/a/b.gguf", ("models", "org", "repo", "main", "a/b.gguf")),
    ("https://huggingface.co/datasets/org/ds/resolve/v1/data%2Fx.parquet",
     ("datasets", "org", "ds", "v1", "data/x.parquet")),
    ("https://huggingface.co/spaces/org/app", ("spaces", "org", "app", None, None)),
])
def test_parse_ref(text, expected):
    r = parse_ref(text)
    assert (r.rtype, r.org, r.repo, r.revision, r.path) == expected


@pytest.mark.parametrize("text", ["", "repo", "https://example.com/org/repo", "org/..", "org/repo/weird"])
def test_parse_ref_rejects(text):
    with pytest.raises(ValueError):
        parse_ref(text)


def test_valid_file_path():
    assert valid_file_path("a/b.bin")
    for bad in ("", "/abs", "a/../b", "a//b", "./a", "a\\b"):
        assert not valid_file_path(bad)


def test_select_files():
    files = [{"path": p, "size": 1} for p in ("a.safetensors", "sub/b.safetensors", "x-Q4_K_M.gguf",
                                               "x-Q8_0.gguf", "README.md")]
    assert [f["path"] for f in select_files(files, {"include": ["*.safetensors"]})] == \
        ["a.safetensors", "sub/b.safetensors"]
    assert [f["path"] for f in select_files(files, {"include": ["*.gguf"], "exclude": ["*Q8*"]})] == \
        ["x-Q4_K_M.gguf"]
    picked = select_files(files, {"files": ["README.md", "missing.bin"]})
    assert picked[0]["path"] == "README.md" and picked[1].get("missing")
    assert len(select_files(files, {})) == 5
