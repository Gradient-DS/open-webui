"""Posting never makes its author a member of a group or direct message channel (GHSA-79v5-rfcw-rq43)."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from open_webui.models.channels import Channel, ChannelMember
from open_webui.models.messages import MessageForm, Messages


@pytest.mark.parametrize('channel_type,joined', [('group', []), ('dm', []), (None, ['outsider'])])
@pytest.mark.asyncio
async def test_a_post_joins_only_a_standard_channel(memory_db, channel_type, joined):
    memory_db.add(Channel(id='target', user_id='owner', type=channel_type, name='original', created_at=1, updated_at=1))
    await memory_db.commit()

    message = await Messages.insert_new_message(MessageForm(content='hello'), 'target', 'outsider')

    assert message.channel_id == 'target'
    members = await memory_db.scalars(select(ChannelMember.user_id).where(ChannelMember.channel_id == 'target'))
    assert list(members) == joined
