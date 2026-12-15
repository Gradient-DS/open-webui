"""Clients cannot impersonate channel webhooks through message metadata."""

from unittest.mock import AsyncMock

from sqlalchemy.orm import Session

from .test_matrix import seed_resource


def test_channel_message_creation_and_edit_ignore_client_metadata(seeded, monkeypatch):
    from open_webui.routers import channels

    monkeypatch.setattr(channels, 'model_response_handler', AsyncMock())
    monkeypatch.setattr(channels, 'send_notification', AsyncMock())
    from open_webui.models.messages import Message

    seeded.run(seed_resource, seeded, 'channel')
    headers = seeded.headers('writer')
    path = '/api/v1/channels/target/messages'
    forged = {'webhook': {'id': 'admin-webhook'}, 'model_id': 'trusted-model'}
    response = seeded.client.post(path + '/post', json={'content': 'hello', 'meta': forged}, headers=headers)
    assert response.status_code == 200, response.text
    assert not response.json().get('meta')
    message_id = response.json()['id']
    with Session(seeded.engine) as db:
        db.get(Message, message_id).meta = {'server_marker': 'keep'}
        db.commit()
    edited = seeded.client.post(
        path + f'/{message_id}/update', json={'content': 'edited', 'meta': forged}, headers=headers
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()['meta'] == {'server_marker': 'keep'}
    with Session(seeded.engine) as db:
        assert db.get(Message, message_id).meta == {'server_marker': 'keep'}
