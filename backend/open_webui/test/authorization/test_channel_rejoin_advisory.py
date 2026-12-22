"""Posting never makes its author a member of a group or direct message channel."""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session


def seed_channel(seeded, channel_type):
    from open_webui.models.channels import Channel, ChannelWebhook

    with Session(seeded.engine) as db:
        db.add(Channel(id='target', user_id='owner', type=channel_type, name='original', created_at=1, updated_at=1))
        db.add(
            ChannelWebhook(
                id='hook', channel_id='target', user_id='outsider', name='hook', token='t', created_at=1, updated_at=1
            )
        )
        db.commit()


def members(seeded) -> list[str]:
    from open_webui.models.channels import ChannelMember

    with Session(seeded.engine) as db:
        return list(db.scalars(select(ChannelMember.user_id).where(ChannelMember.channel_id == 'target')))


@pytest.mark.parametrize('channel_type,joined', [('group', []), ('dm', []), (None, ['outsider'])])
def test_a_post_joins_only_a_standard_channel(seeded, channel_type, joined):
    from open_webui.models.messages import MessageForm, Messages

    seed_channel(seeded, channel_type)

    message = seeded.run(Messages.insert_new_message, MessageForm(content='hello'), 'target', 'outsider')

    assert message.channel_id == 'target'
    assert members(seeded) == joined


def test_a_kept_webhook_does_not_bring_a_removed_member_back(seeded):
    seed_channel(seeded, 'group')

    response = seeded.client.post('/api/v1/channels/webhooks/hook/t', json={'content': 'hello'})

    assert response.status_code == 200, response.text
    assert members(seeded) == []
    listing = seeded.client.get('/api/v1/channels/target/messages', headers=seeded.headers('outsider'))
    assert listing.status_code == 403, listing.text
