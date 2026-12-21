"""Zip-based documents are size-checked by content, whatever the upload is called."""

import zipfile

import pytest
from open_webui.retrieval.loaders.main import Loader

EXPANDED_BYTES = 20 * 1024 * 1024


def _archive(path, expanded_bytes: int) -> str:
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('xl/worksheets/sheet1.xml', b'\0' * expanded_bytes)
    return str(path)


@pytest.mark.parametrize(
    'filename,content_type',
    [
        ('book.xlsx', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
        ('book.xls', 'application/vnd.ms-excel'),
        ('book.bin', 'application/octet-stream'),
        ('book', ''),
    ],
)
def test_an_archive_that_expands_too_far_is_refused_under_any_name(tmp_path, filename, content_type):
    path = _archive(tmp_path / 'upload', EXPANDED_BYTES)
    with pytest.raises(ValueError, match='too large after decompression'):
        Loader()._get_loader(filename, content_type, path)


def test_an_ordinary_archive_and_a_legacy_spreadsheet_still_get_a_loader(tmp_path):
    small = _archive(tmp_path / 'small', 1024)
    assert Loader()._get_loader('book.xls', 'application/vnd.ms-excel', small) is not None

    legacy = tmp_path / 'legacy.xls'
    legacy.write_bytes(b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1' + b'\0' * 512)
    assert Loader()._get_loader('legacy.xls', 'application/vnd.ms-excel', str(legacy)) is not None
