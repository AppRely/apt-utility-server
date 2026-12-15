from types import SimpleNamespace

import pytest
from django.core.exceptions import ValidationError

from src.files.validators import MAX_FILESIZE, validate_file_size


class TestFileValidators:
    def test_accepts_files_up_to_max_filesize_boundary(self):
        at_limit = SimpleNamespace(size=MAX_FILESIZE)
        assert validate_file_size(at_limit) is at_limit

    def test_rejects_files_exceeding_max_filesize(self):
        oversized = SimpleNamespace(size=MAX_FILESIZE + 1)
        with pytest.raises(ValidationError, match="10MB"):
            validate_file_size(oversized)
