"""Delivered sandbox files: the one mapping from the agent's element to a message's file reference."""

import pytest
from open_webui.soev import sandbox_files

FILE_OBJECT, PAGE_OBJECT = 'd' * 32, 'e' * 32


def element(**changes) -> dict:
    return {
        'type': 'sandbox-file',
        'id': 'fictional-element',
        'name': 'Fictional plan.docx',
        'file': {
            'id': FILE_OBJECT,
            'media_type': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
            'size': 12,
            'sha256': 'f' * 64,
        },
        'pages': [{'id': PAGE_OBJECT, 'media_type': 'image/png', 'sha256': 'c' * 64, 'size': 3}],
        'language': 'en',
        'profile': 'strict',
        'version': 1,
        **changes,
    }


def test_a_delivered_file_names_its_thread_objects():
    assert sandbox_files.delivered_files([element()], 'fictional-thread') == [
        {
            'type': 'workspace',
            'name': 'Fictional plan.docx',
            'content_type': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
            'size': 12,
            'thread_id': 'fictional-thread',
            'element_id': 'fictional-element',
            'object_id': FILE_OBJECT,
            'pages': [PAGE_OBJECT],
            'version': 1,
            'edits': None,
        }
    ]


@pytest.mark.parametrize(
    'changes',
    [
        {'file': {'id': 'owner/workspace/plan.docx', 'media_type': 'text/plain', 'size': 1}},
        {'file': {'id': FILE_OBJECT.upper(), 'media_type': 'text/plain', 'size': 1}},
        {'file': {'id': FILE_OBJECT, 'size': 1}},
        {'file': None},
        {'pages': [{'id': 'owner/page-1.png'}]},
        {'pages': 'not a list'},
        {'version': 0},
        {'name': None},
    ],
)
def test_an_element_that_names_no_valid_object_is_left_out(changes):
    other = element(id='other', file={'id': '0' * 32, 'media_type': 'text/csv', 'size': 1}, pages=[])
    assert [file['element_id'] for file in sandbox_files.delivered_files([element(**changes), other], 'thread')] == [
        'other'
    ]


def test_only_delivered_file_elements_count_and_the_thread_must_be_valid():
    assert sandbox_files.delivered_files([{'type': 'search-result', 'id': FILE_OBJECT}, 'text'], 'thread') == []
    assert sandbox_files.delivered_files([element()], 'not a thread/id') == []


def test_a_long_name_fits_the_download_name_limit():
    assert len(sandbox_files.shown_name('x' * 400 + '.csv')) == sandbox_files.MAX_NAME


@pytest.mark.asyncio
async def test_a_reload_rebuilds_the_files_a_message_delivered():
    from open_webui.soev.chat_presentation import present_projection
    from open_webui.soev.threads import ProjectionPage
    from open_webui.test.soev.test_threads import page

    projected = ProjectionPage.model_validate(page(3, 5))
    projected.messages[0].content = {
        'role': 'assistant',
        'text': '',
        'tool_calls': [{'id': 'c1', 'name': sandbox_files.SANDBOX_TOOL}],
    }
    projected.messages[1].content = {'role': 'assistant', 'text': 'Done.'}
    raw = [
        {'position': 1, 'type': 'input', 'stream': 'root', 'payload': {}},
        {
            'position': 3,
            'type': 'model_output',
            'stream': 'root',
            'payload': {'tool_calls': [{'id': 'c1', 'name': sandbox_files.SANDBOX_TOOL, 'arguments': {}}]},
        },
        {'position': 4, 'type': 'tool_output', 'stream': 'root', 'payload': {'call_id': 'c1', 'elements': [element()]}},
        {'position': 5, 'type': 'model_output', 'stream': 'root', 'payload': {'content': 'Done.'}},
    ]
    result = await present_projection(projected, raw)
    (delivered,) = result.messages[0].content['files']
    assert delivered['thread_id'] == 'fictional-thread' and delivered['object_id'] == FILE_OBJECT
    assert 'files' not in result.messages[1].content
