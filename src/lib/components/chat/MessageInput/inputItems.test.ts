import { describe, expect, it } from 'vitest';

import {
	INPUT_ITEMS,
	barItemIds,
	inputItemOrder,
	itemState,
	normalizePins,
	usedItemIds
} from './inputItems';

describe('input items', () => {
	it('lists every menu item as pinnable, meetings included, in menu order', () => {
		expect(INPUT_ITEMS.every((item) => item.pinnable)).toBe(true);
		const order = inputItemOrder(['a', 'b']);
		expect(order.indexOf('attach_meetings')).toBe(order.indexOf('attach_notes') + 1);
		expect(order.slice(order.indexOf('document_writer') + 1, order.indexOf('tools'))).toEqual([
			'workspace',
			'filter:a',
			'filter:b'
		]);
	});

	it('maps tool states and booleans to off / on', () => {
		expect(itemState('auto')).toBe('on');
		expect(itemState('off')).toBe('off');
		expect(itemState(true)).toBe('on');
		expect(itemState(false)).toBe('off');
		expect(itemState(0)).toBe('off');
		expect(itemState(2)).toBe('on');
		expect(itemState(undefined)).toBe('off');
	});
});

describe('composer bar', () => {
	const order = inputItemOrder(['f1']);

	it('shows pinned items and active items, in menu order, each once', () => {
		const ids = barItemIds({
			order,
			pinned: ['tools', 'attach_meetings', 'web_search'],
			states: { web_search: 'on', live_mail: 'on', image_generation: 'on', 'filter:f1': 'on' }
		});
		expect(ids).toEqual(['attach_meetings', 'live_mail', 'web_search', 'filter:f1', 'tools']);
	});

	it('leaves out items that are off and not pinned, and stale pins', () => {
		expect(
			barItemIds({ order, pinned: ['gone', 'filter:old'], states: { code_interpreter: 'off' } })
		).toEqual([]);
	});

	it('keeps items used earlier in the chat after they are switched off', () => {
		const ids = barItemIds({
			order,
			pinned: [],
			states: { web_search: 'off', live_mail: 'on' },
			used: ['web_search', 'live_mail']
		});
		expect(ids).toEqual(['live_mail', 'web_search']);
	});

	it('respects what is allowed here (restrictions, data separation)', () => {
		const ids = barItemIds({
			order,
			pinned: ['knowledge'],
			states: { web_search: 'on' },
			allowed: (id) => id !== 'web_search'
		});
		expect(ids).toEqual(['knowledge']);
	});
});

describe('used items', () => {
	it('adds items that are active now, keeping the ones already used', () => {
		expect(usedItemIds(['tools'], { web_search: 'on', code_interpreter: 'off' })).toEqual([
			'tools',
			'web_search'
		]);
	});

	it('returns the same array when nothing new is active', () => {
		const used = ['web_search'];
		expect(usedItemIds(used, { web_search: 'off', skills: 'off' })).toBe(used);
	});
});

describe('pin set', () => {
	it('keeps stored pins, dropping junk and duplicates', () => {
		expect(normalizePins(['a', 'b', 'a', 3, '', null])).toEqual(['a', 'b']);
		expect(normalizePins(undefined)).toEqual([]);
		expect(normalizePins('a')).toEqual([]);
	});
});

it('external connections can be pinned, shown while selected and hidden when unavailable', () => {
	const order = inputItemOrder();
	expect(INPUT_ITEMS.find(({ id }) => id === 'external_connections')).toEqual({
		id: 'external_connections',
		section: 'tools',
		pinnable: true
	});
	expect(barItemIds({ order, pinned: [], states: { external_connections: itemState(2) } })).toEqual(
		['external_connections']
	);
	expect(
		barItemIds({ order, pinned: ['external_connections'], states: {}, allowed: () => false })
	).toEqual([]);
});
