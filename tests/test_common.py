import pytest

from kop_online_library.common.errors import ErrorCode
from kop_online_library.common.result import Result, ResultStatus


def test_successful_result():
    result = Result[int].success(10)

    assert result.status == ResultStatus.SUCCESS
    assert result.is_success
    assert result.data == 10
    assert result.error_code is None
    assert result.error_message is None


def test_successful_result_without_data():
    result = Result[None].success(None)

    assert result.is_success
    assert result.data is None


def test_failed_result():
    result = Result[int].failure(
        ErrorCode.STORAGE_ERROR,
        "Storage operation failed",
    )

    assert result.status == ResultStatus.FAILURE
    assert not result.is_success
    assert result.data is None
    assert result.error_code == ErrorCode.STORAGE_ERROR
    assert result.error_message == "Storage operation failed"


def test_failed_result_cannot_contain_data():
    with pytest.raises(ValueError):
        Result[int](
            data=10,
            error_code=ErrorCode.STORAGE_ERROR,
            error_message="Storage operation failed",
        )


def test_failed_result_requires_error_message():
    with pytest.raises(ValueError):
        Result[int](error_code=ErrorCode.STORAGE_ERROR)


def test_successful_result_cannot_contain_error_message():
    with pytest.raises(ValueError):
        Result[int](error_message="Unexpected error")